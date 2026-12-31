# webapp/CLAUDE.md
The React web app. Setup, env variables (`REACT_APP_QABOARD_HOST`, default `http://localhost:5151`), how data flows:
`README.md`. Most modules start with a comment that says what they decide and what must hold: read it before changing one.
Pieces that must agree with Python: root `CLAUDE.md`, "Change together".

## Commands
```bash
npm start                          # Vite dev server, on port 3000. Needs a server: skill dev-server
npx vitest run src/viewers/series  # the tests of a folder or a file
npm test -- --run                  # all of them: ~3 min on 4 idle cores
npm run lint && npm run typecheck  # oxlint, tsc
npm run build && npm run e2e       # Playwright smoke tests (e2e/) on the production build, mocked API
E2E_BROWSERS=firefox,webkit npm run e2e  # in other browsers. With docker: ../tests/realworld/browsers/run.sh --e2e
npm run bench                      # performance measurements (e2e/perf/); `-- startup`: over a network, ~1 min
```
While iterating, name the tests' folder: `vitest related` and `--changed` also run every test that renders the app, a
tenth to half of them for most files.

## Stack
React 19 (function components, React Compiler), TanStack Query (server state), Zustand (user preferences), the URL for
what's selected (`src/routing/selection.js`), Blueprint 6, React Router 8, D3, Plotly.js 4, Monaco; Vite 8.
- Popovers: always `<PopoverNext>`, never Blueprint's `<Popover>` (it mis-positions content with React 19).
- Headings: one `h1` per page (its name), then levels by structure without skips; the size is a class (`.qa-h4` looks
  like an h4). `<Heading look={4}>` takes the level where it is (`components/headings.jsx`), and so do the titles of
  `Callout` (from `headings.jsx`) and `NonIdealState` (from `states.jsx`): lint refuses Blueprint's.
- Tabs: when the content isn't a `<Tab panel>`, render it in `<TabPanels>` (`components/TabPanels.jsx`). Only `Tab`s go in
  `<Tabs>`, each with a `disabled` (`disabled={false}`): without it, ← → skip it (React 19 ignores Blueprint's default).
- Styles: CSS modules for new code. The props of a styled component that aren't HTML attributes start with `$`
  (`$isExpanded`): styled-components forwards the others to the DOM.
- Plots: give each figure a `uirevision` (what it shows), else a redraw (theme, width...) resets people's zoom and 3D view.
  Name the axes in the layout: Plotly forgets the zoom of the others.
- First load: `chunks.js` puts what the app starts from in a few files, apart from the file browser's (the build fails when
  one would load the other); `earlyLoad.js` has `index.html` ask for the main pages' files and the commit early. Change
  the URL `commitQuery` asks and its test fails: keep both the same, else browsers download commits twice.
- Loading must not move the page: a viewer keeps about its height while its code and files load (`viewers/loadingRoom.jsx`),
  and the commit page waits up to a second for the reference and the project (`useIsOpening`). Tested in `e2e/images.spec.js`.
- Coming back to a list must not show it loading: what's kept between visits, and what isn't, is in `api/queryClient.js` (`kept_list`). An
  answer that people have nothing somewhere decides what they see: check it again before you remember it (`useOwnResults`).
- Icons: write their names as literals in the code (`icon="add"`, in any expression or map). A name built at runtime
  (`` `${x}-sign` ``) or read from data shows a moment later (`blueprintIcons.js`). There are no icon fonts.

## Where things are (`src/`)
- **Pages**: `home/`, `explore/`, `commitLists/` (a project's commits, batches, branches and Trends), `commitPage/` (a commit's results: its header
  and options; its parts are `comparison/`, `layouts/`, `viewers/`, `metrics/`, `artifacts/`...), `runs/`, `inputs/`, `milestones/`, `people/`,
  `activity/`, `storage/`, `files/` (the file browser), `projectAdmin/`, `admin/`, `settings/`, `login/`.
- **On every page**: `sider/`, `AppNavbar.jsx`, `palette/`, `routing/` (routes, and what the URL selects), `hooks/` and `api/` (server data).
- **Shared**: `components/`, `metrics/` (which metrics, how they are defined and shown), `batches/` (whether one can run, by whom),
  `integrations/`, `utils/`, `design/` (theme, colors), `telemetry/`.
- A test is in the `__tests__/` next to what it tests. No folder named `commits`: `.gitignore` leaves out the results `qa` saves there.

## Types
The data has types, in comments: the `.js` files of `api/`, `hooks/`, `selectors/`, `comparison/`, `matching/`, `routing/`, `metrics/`,
`utils/` and `commitLists/` start with `// @ts-check` (`src/__tests__/types.test.js`), and `npm run typecheck` checks them. Components (`.jsx`) aren't checked.
- **What is a run, a batch, a commit, the selection, the comparison**: `src/api/types.d.ts`. Read it first. What the server
  answers, before `api/normalize.js`: `src/api/schema.d.ts`, generated from `backend/backend/openapi.yaml` by `uv run tests/scripts/api_types.py`.
- `/** @import { Run } from "../api/types" */`, then `/** @type {(output: Run) => string} */` or `/** @param {Run} output */` above
  the function. Types only: no comment that says in words what the type does.
- Say what is true, `null` and `undefined` too: a cast hides a bug. A line that can't be checked: `// @ts-expect-error <why>`.

## Tests
- `findBy*`/`waitFor` wait up to 5 s (`src/setupTests.js`): don't add per-call timeouts.
- Module-level state outlives a test, and CI runs them in a random order. Zustand stores and fake timers are reset after each
  test; register a new registry with `resetAfterEachTest` (`src/testState.js`).
- To check that something doesn't happen, don't sleep: `vi.useFakeTimers()` before it, then
  `await act(() => vi.advanceTimersByTimeAsync(1000))`. With `findBy*`/`waitFor`: `{ shouldAdvanceTime: true }`.
- **When you reword or move something in the UI, grep `e2e/` and `docs-media/shots/` for its text**: they find elements by
  text and role, and unit tests don't catch it.
- **e2e specs import `test` from `e2e/fixtures/test.js`**, not from Playwright: it's what lets them run in Firefox and WebKit. What differs between browsers,
  and how we know: `tests/realworld/browsers/FACTS.md`.
- e2e serves `build/`: build first. A server already on its port is reused, e.g. another checkout's with another build: set
  `E2E_PORT` when you work in several.

## Standalone viewers
They import only third-party packages and their own files (never the app), the app reaches them only through an adapter,
loaded lazily, and their CSS doesn't leak: other apps, `qa mcp`'s app and the playgrounds use them alone.
- Checked: `src/image-viewer/` (its `core.test.js`), `src/viewers/{benchmarks,events,flamegraph,parallel,audio,timeline,transcript,rerun,binary}/`
  (`src/viewers/__tests__/isolation.test.js`: add a new viewer there), `src/trends/`. Also `viewers/junit/JunitReport.jsx`.
- **Playgrounds**: each shows one with generated data. `npm start`, then open `/<name>.html` for the `*.html` files here (e.g.
  `/image-viewer.html?images=5`, `/image-viewer.html?edit` (editable regions), `/metrics-table.html?runs=2000&metrics=30`); the parameters are at the top of its `playground.jsx`.
- `binary/`: reads bytes from a source (`source.js`: HTTP ranges, a `File`, the tools of `qa mcp`), never a large file whole without a click. What it says of a file must stay
  what `qa mcp` says (`qaboard/binary.py`, `binary_diff.py`): `__tests__/same.test.js`, on `tests/fixtures/binary/`. Playground: `/binary-viewer.html?case=image`.
- `rerun/`: the package is pinned, its JS API changes between versions. Its WebAssembly is 75 MB. Headless Chromium needs
  SwiftShader for it (`e2e/recordings.spec.js`), and Playwright's emulated device scale factor breaks its UI: screenshots at
  2x need a real one (`docs-media/shots/lib/window.ts`).
- **The app of `qa mcp`** (`src/mcp-app/`) is one HTML file built apart (`npm run build:mcp-app`, part of `npm run build`): the
  build fails when it imports a file of the web app other than the standalone viewers and those listed in `vite.mcp-app.config.js`. What it shows is written by whoever sent
  the results, maybe with a `qa` of another version: render it as text (`text()` in `format.js`), never as HTML. Checked in a
  real host by CI: `tests/mcp_app/README.md`.

## One place for each decision
- **Views of the commit page**: ids, names and icons in `src/routing/views.js`. Write the new ids only (`visualizations`,
  `output-files`...); `normalize_view` reads the older ones, that `qa` and the backend still put in links.
- **Which metrics show** where there isn't room for all: `src/metrics/keyMetrics.js`, never a list of its own.
- **Small helpers** (`plural`, `is_number`, `time_ago`, `useDebounced`, `useMediaQuery`...) and the messages after an action (`showSuccess`,
  `showError`) are in `src/utils/`: look there before you write one. Only the standalone viewers have their own copies.
- **Batch names**: `batch_name()` in `utils/batchName.js`. The CI's batch is called `default`, its label, never "CI batch".
- **Who is compared**: which results are shown, which one is the baseline and which run of a reference matches come from
  `useComparison().sides` (`src/comparison/sides.js`), never decided elsewhere. The UI and docs say "baseline"
  (not "anchor", its name until December 2026: still the image viewer's props; the URL says `base=`).
- **What shows over runs' images** (the annotations they used, the boxes they logged, sets of annotations...), and what people turned on:
  `src/viewers/images/runLayers.js`. How layers are drawn: `src/image-viewer/layers.js`.
- **What renders again**: pages show hundreds of run cards, that must only render for what they show. In cards and viewers, never
  `useComparison()` nor `useSelected()`, that change with any option of the URL: `usePage()`, `useSides()`, `useLabels()`, or
  `useComparisonStore()` in handlers (top of `src/comparison/useComparison.js`). `?run=` isn't in the selection: read it from
  `currentRun.js`. Data keeps the same objects when it didn't change (`shared_selection`, TanStack Query's sharing): build no
  new ones in props or context values. Tested in `ComparisonProvider.test.jsx`; `npm run bench` counts the renders.
- **What a run card costs**: one that people haven't scrolled to is `UnseenCard` (`viewers/OutputCard.jsx`), without queries, effects nor
  listeners, and CSS skips its layout and paint (`App.css`). Once seen a card is never unmounted, nor skipped: people zoomed, scrolled,
  picked options in it, and its viewers follow the others'. So all the cards are in one keyed list, with the sections' headers among
  them, and those of a folded section or left out by a filter are *put away*, hidden (`OutputCardsList.jsx`). What reads the sections
  on the page: `attention/sectionElements.js`. Image viewers get frames only while something happens (`image-viewer/frames.js`): what
  draws in one by itself calls `wake()`.
- **What a page compares with when nobody chose**: `src/comparison/defaultReference.js`, and `sameInputs.js` for the batches that ran
  the same inputs. A reference that ran none of them is `unrelated_reference` (`compute_batches`): the page says it once
  (`matching/UnrelatedReference.jsx`), so what warns about each run stays quiet.
- **What references are called** when people didn't name them ("main", "main · Sep 2", "nightly"): `src/comparison/names.js`,
  its rules and a table of situations in its test. Read `useComparison().references` and `labels`; until `name_pending` is
  false, show a placeholder. Never write these names in links.
- **The current run** (`?run=`) and the runs' order: `src/routing/currentRun.js`. Views say which runs they show (`useShownRuns`) and
  mark their elements with `data-run`; rows open their run through `OpensRunsContext` (`metricsTable/openRuns.jsx`). The run
  pane's keys are in `components/runPane/keys.js`, `j` and `k` in `src/attention/runKeys.js` and `viewers/runCards.js`. Opening it from
  a tile, and closing it, is animated: wrap them like `components/runPane/transition.js` says.
  Design: `docs/design/exploring-runs.md`.
- **Layouts of the runs** in Visualizations (Cards, Sheet, Tiles, Rows): `src/layouts/layout.js` says which one shows
  (`?layout=`, else the preference `runsLayout`) and where each makes sense; images ask `useContactSheet()`. Tiles and rows
  render by the thousand: no component that measures itself, like Blueprint's `Tag` or `Text`. Which image stands for a run
  (its cover): `layouts/cover.js` and `coverNames.js`, one choice for all the runs of the page.
- **Small edits that show before the server answers** (favorites, pins, archiving a collection...): `api/optimistic.js`,
  never a hand-made rollback. Who can access what, and dialogs that keep what people typed, wait for the server.
- **Server paths** (copy a folder's path, its Windows path): only through `useSharedPaths()` (`hooks/server.js`) and
  `components/logs/DirectoryActions.jsx`. Where people don't open the server's folders, offer links.
- **Plots compared** (`viewers/plotly/`): on the same axes or side by side, `compare.js`; what people chose, `choice.js`; whose
  curves are drawn how, `merge.js` and `styles.js`; side by side, the same ranges, `align.js`. `gallery.js` has a figure of
  each kind, for the tests and `/plotly-viewer.html`: add one with a new kind.
- **Runs' local changes** (`components/LocalChanges/`): which files matter, the lines shown and what differs between two patches
  come from `patch.js`; whether runs ran the same code, from `state_key` and `compare_code` in `localChanges.js`.
- **The order of the visualizations** on the cards (people's, else the project's): `viewers/viewOrder.js`.
- **Simulation of a run** (`?selected_views=simulation&simulation=<run>&simulated=<run>`, the **Tweak** button of cards):
  `simulation/`. `chain.js` reads the blocks and streams the project describes, `request.js` runs one run again as a
  batch of the commit (`sim-<input>-<run>`), whose runs are the history. The page's header is then about that run (`RunHeader.jsx`).
  Its look (`--sim-*` in `simulation.css`, `clean.css`: a second one by day) also covers the sidebar and header while it's open
  (`chrome.css`), and by day the sidebar's icons (`PixelIcons.jsx`: a new entry of the commit page needs its drawing).
- **File types** the viewers recognize: `viewers/fileTypes.js`.
- **Run tests / tuning** (`components/tuning/`): the values to try have one model, `model.js`, and the form is filled from
  elsewhere only through `prefill.js`. What describes the input (crops, ROIs) isn't a parameter: `input_like` in `analysis.js`, `describes_input` in `utils/runArea.js`.
  What the project's `params()` hook describes: `ProjectParams.jsx` asks for it, `params.js` says what it means, `check_value` (`values.js`) checks values.
  `LegacyTuningForm.jsx` is the previous form: don't add features to it.

## Release notes ("What's new")
- Vite reads `website/release-notes/*.md` when it builds, serves or tests: nothing to generate, and the frontend image is built
  from the repo root (`Dockerfile`). `QABOARD_RELEASE_NOTES_DRAFTS=1 npm start` shows drafts.
- On a production build (`npm run preview`, e2e, a deployed server) the popup covers the page: mark notes seen first,
  `localStorage.setItem('qaboard.release-notes.last-seen', '9999-12-31')` (Playwright: `page.addInitScript`). It is off with
  `npm start`; `QABOARD_RELEASE_NOTES_POPUP=1 npm start` turns it on.
