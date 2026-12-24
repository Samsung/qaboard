# To do: web app

What each section means: [README.md](README.md).

- **Performance**: measure with `npm run bench` before and after (`BENCH_OUTPUTS=5000 BENCH_COMMITS=1000` magnifies). On a
  busy machine its `cpu` column (main-thread time) varies much less than `time`.
- **Accessibility**: `e2e/accessibility.spec.js` checks the rules already fixed. Fixed everywhere means a rule there.
- **Dependencies**: last reviewed in November 2026 (`npm outdated`, `npm audit`).

## To fix

### Pages and viewers
- Since Together is the default, each stacked reference that stays ticked loads all its runs (slow for commits with
  thousands of runs), and adds one or two tiled image viewers per run card: past a handful of references, the page gets
  slow. Loading only the runs matched to the cards shown would help. [M, no change]
- **ToF viewer, small leftovers**: pressing <kbd>G</kbd> throws when the frame has no ground truth point cloud (`pointcloud_gt.visible` in `keyboard`, `viewers/tof/TofOutputCard.jsx`), and the run cards' tags show its `frames` metric, a list, as JSON with "NaN%" next to it (`MetricsTags` in `components/metrics.jsx`).
- **Phones, what's left** (December 2026; pages fit 412 and 320 px wide since then: the sidebar opens from a menu button, `max-width: 640px` rules in `App.css`, `layout.js`'s `Section`, `TableScroller`, `metrics.jsx`). The commit page's **View options** open from a floating button at the bottom, as a sheet (`SidePanel.jsx`, no rail on phones); the commits list's and Trends' bars (`AppNavbar.jsx`) fit one row down to 360 px (search and filter are an icon that opens over the bar). Compact commit rows are two lines under 480 px of list (grid areas in `CommitRow.jsx`), without the copy-hash button. The commit page's header drops the commit's message and its milestone, link, reload and "+ Reference" buttons on phones, its ≠ tags too, and cuts a long batch's name (never how many runs failed): a second row per side would need the pages' top offsets to follow it. Wide metrics tables scroll in their box at every width (`TableScroller`). Plotly figures have no mode bar on phones (`plotConfig` in `PlotlyPlot.jsx`); figures that set a width in pixels in their layout (users' Plotly JSON) are still cut at the card's edge. Touch targets under 32 px are left in the commit page's header (the sides' names, 22 px; the batch pickers' carets) and the failed runs' list (a tag's menu caret, the locate button). The feedback button floats over the bottom right of drawers (What's new). Run cards clip what's wider than the screen on phones (`overflow-x: clip` in `App.css`, so logged media's timeline still sticks): content that needs it should scroll in its own box, like `TableScroller`. Not checked on a real phone: iOS Safari (OpenSeadragon's cooperative gestures, `touchFirst` in `image-viewer/comparison.js`, were only checked with Chrome's touch emulation), the feedback button over cards' bottom right. To look: the dev server (skill `dev-server`) and a Playwright context with `devices['Pixel 7']`; `minimum-scale=1` (`index.html`) keeps the layout viewport at the phone's width, so check `window.innerWidth` stays the device's: a page wider than the screen used to zoom out, and turned the phone rules off.
- **Image viewer, full screen: zooming keeps the empty bands** above and under the images (their panes keep the images'
  aspect ratio, `pane_height` in `ImageViewer.jsx`). The video viewer's panes grow with the zoom since December 2026
  (`viewers/videos/layout.js`). Here OpenSeadragon owns the zoom, and synced viewers and tiles must follow. [M, no change]

### The app of qa mcp
- **A third of the app is Blueprint's stylesheet** (510 of 1800 kB), most of it for components the bundled viewers don't
  use. It loads in a quarter of a second anyway; pruning it by the classes the bundle names would halve it. [S, MCP]

### Performance
- **First load, next** (December 2026, `npm run bench -- startup`): the entry is 10 files instead of 71, but the commit and commits pages still add ~15 each, half of them under 5 kB (they're asked for early, together, so they cost less). Then the API: a page starts with 6-8 requests, and over HTTP/1.1 browsers send 6 at a time. HTTP/2 needs TLS: where a proxy in front of nginx serves it, both matter less.
- **Commit page polling**: refreshes send back the commit's ETag and keep their data on a `304` (`get_unless_unchanged` in `src/api/queries.js`): nothing is downloaded when nothing changed (2.3 MB per refresh for 5000 outputs before). The main-thread cost of a refresh didn't change measurably (55-70 ms in `npm run bench`, "commit page: refresh, nothing changed"), and the server still serializes the whole commit to hash it (`conditional_json` in `backend/backend/api/commit.py`). Next, if servers are busy: a cheap fingerprint from SQL, or the summary first (`with_outputs=false`), to answer `304` without serializing. The intervals (`pendingRefetchInterval`) could then be shorter for big commits.
- `src/api/queryClient.js`: TanStack's persister dehydrates the whole cache on every cache event (we skip writing when nothing persisted changed, not the dehydration). Each output card adds 2 manifest queries, so it grows with the Visualizations.
- **Blueprint's icons** (`blueprintIcons.js`): both sizes are registered for every name (`blueprint-icons` 55 kB gzip, of which ~20 kB is Blueprint's own code); only icons drawn at 20px or more need the 20px paths, about half of it.

### Accessibility
- Small ones: the header's pickers without results are a `listbox` without options (`aria-required-children`, `HeaderPickers.jsx`); muted text on the version shown on a collection's page, light (`.qa-versions a[aria-current]`, 4.0:1, `color-contrast`); a link told apart only by its color on a project's Admin → Storage and Secrets (`link-in-text-block`).

### Code, tests and dependencies
- **Node on SIRC GitLab runners** is 22.14 (SIRC's site repository, `sirc/.envrc`), close to the minimum the toolchain supports (22.12). Move them to Node 24 LTS like Docker and GitHub Actions.
- Run the Playwright smoke tests (`npm run e2e`) in GitLab CI too. They run in GitHub Actions; the LSF runners need Chromium (`npx playwright install chromium` through the proxy, or use `PLAYWRIGHT_CHROMIUM_EXECUTABLE`).
- **One class component is left** (besides `ErrorBoundary`): `TofOutputCard` (`src/viewers/tof/`, three.js). Convert it when someone can check it visually. The upgrade to three.js 0.188 (December 2026) left it as is, so that before/after screenshots had one cause of change; they used synthetic frames and software WebGL. Its `PointerLockControls.js` is an old copy with a yaw/pitch rig that `setControls` relies on: three.js's own turns the camera itself.
- The React Compiler skips 36 components/hooks in 30 files (December 2026, `REACT_COMPILER_LOG=1 npm run build`, a line per reason; it was 60 in 53). They render as before, unmemoized. By cause: `'use no memo'` on purpose (10: `VirtualTbody`, `InputGrid`, `loadable`, the image and video viewers' panels; three of them are logged with another reason, before the directive is read), `finally` or a `try` without `catch` (10, mostly dialogs that save: `CollectionDialogs.jsx`, `CollectionPage.jsx`, `InputsPage.jsx`, `CheckFiles.jsx`, `Feedback.jsx`, `SecretsPage.jsx`, `FileBrowser.jsx`, `BatchPicker.jsx`, `RecordingViewer.jsx`), existing `useMemo`s it can't preserve (5: `metrics.jsx`, `runNames.jsx`, `OutputCard.jsx`, `useCrops.js`, `RegionsTriage.jsx`), libraries it won't touch (4: TanStack Table/Virtual in `JunitReport`, `BenchmarksReport`, `TableView`, `EvolutionStrip`), conditions inside try/catch (4: `useLogTail.js`, `LegacyTuningForm.jsx`, `ExportDialog.jsx`, `analysisPanel.jsx`), `import()` (1: `RecordingViewer.jsx`). Check these before turning them on, memoizing could make them stale: `Profiles` in `analysisPanel.jsx` reads the viewer's zoom from its controller as it renders, `ParametersTable.jsx` numbers its rows from a module counter as it renders, `VideoCompare.jsx` (an arrow function as a default value) renders the `'use no memo'` panels. Rewrite the hot ones (`OutputCard.jsx`, `metrics.jsx` on the commit page) when profiling shows them; revisit the rest with newer compiler versions.
- styled-components is in maintenance mode: prefer CSS modules for new code. The v5 prop-forwarding layer (`StyleSheetManager` in `src/App.jsx`) is gone: new styled components must use transient props (`$isExpanded`, checked by `src/__tests__/styledProps.test.js`).

## To decide

### Pages and viewers
- Found by an agent integrating a new project from the docs only (November 2026):
  - Metrics without a noise level: sub-millisecond timings of unchanged code are colored as 20-40% regressions in the
    Metrics diff. Benchmarks have "within the reported spread"; a per-metric tolerance (`Metric(..., tolerance=)`,
    metrics.yaml) would cover the rest, in the gate too. [M, API]
- Several references together (the image viewer's default once two references are stacked, "One at a time | Together"
  after the reference tabs, November 2026): only the image viewer and the metrics show them; every other viewer (videos,
  plots, text, benchmarks, flame graphs...) still compares with the selected reference only. [L, behaviour]
- Tuning: what describes the input, not a parameter (`input_like` in `webapp/src/components/tuning/analysis.js`,
  December 2026) is guessed: names like `roi`/`crop`/`bbox`/`region`, or values other than numbers each used by a
  single test. Left: no way for a project to say it (a qaboard.yaml list of parameters, or of input settings), so a
  batch on one image with many command lines still shows as a tuning.
- **Constraints in `qa optimize`**: Optuna 5's `trial.set_constraint()` would allow "best quality with runtime under
  X" (`qaboard/optimize.py`, the config, the report). 2-3 days.
- **Feedback** (`src/feedback/`, December 2026): see whether people use it, from the usage events `feedback_open` (with `via`: button, cheat-sheet, command-palette) and `feedback_sent`, and how many hide the button (`feedbackButton` in their preferences). Not done yet: **screenshots** (the most useful part of a bug report; they need a place to keep files, the audit event's `meta` isn't one), and an **inbox for the admins** (feedback is an audit event: read in emails and **Admin → Audit log**, gone after `audit.retention_days`, with no "done" status). Check on staging that the button doesn't cover controls at the bottom right of pages: fixed bars leave it room with `padding-right: var(--qa-feedback-room, 0px)` (the tuning form's does).
- Tuning ideas: a Pareto frontier that accounts for noisy metrics, and initial guesses (e.g. clustered from past runs) for the Bayesian optimization.
- **Point clouds, next**: picking a point for its coordinates and values (a GPU picking pass: raycasting millions of points is slow), LAZ files (laz-perf, WebAssembly), distances with several workers (2 clouds of 5M points against a ground truth of 5M: ~17 s of computing in one worker in Node, ~25 s in headless Chromium), and an option to read every point of clouds over `MAX_POINTS` (`pointcloud/cloud.js`). Frame times were only measured in headless Chromium, where WebGL runs on the CPU (`e2e/perf/pointcloud.bench.js`): measure on a GPU.
- **Flame graphs on a canvas**: d3-flame-graph 5 still renders SVG recursively, so `viewers/flamegraph/profile.js` drops narrow and deep frames. Our own canvas renderer, like `viewers/parallel/`, would lift those limits (3-4 days).

### The app of qa mcp
- **Series, Plotly figures and logged media show a table and thinned curves**, not their viewers, which draw with
  Plotly (4 MB). Audio and video don't open. [L, MCP]

## To check

### Pages and viewers
- The e2e test `command palette` (`e2e/smoke.spec.js`) fails now and then on a loaded machine: Enter closes the palette and stays on the page. Its items come from a deferred value (`palette/CommandPalette.jsx`): is it only the test, or can people who type fast and press Enter open the wrong item?
- **Commits page**: `from=2026-09-17` showed 9/18 while `from=2026-09-10` showed 9/10: a time zone off-by-one?
  Not reproduced. The URL is read as local days (`date_range_from_query`), and the picker now reads typed dates in
  the browser's locale (`parse_local_date`, it used `new Date(str)`, US order only). If it's seen again, note the
  browser's locale and time zone.
- **Check the viewers on staging after the state migration**: images (OpenSeadragon/IIIF, auto-ROIs, crops), ToF point clouds, SLAM, flame graphs, bit-accuracy trees, the tuning forms. They now fetch files with TanStack Query and `fetch` instead of axios, and most were rewritten as function components. Unit tests cover their logic, not their rendering. The ToF viewer also draws on demand since October 2026, checked with synthetic point clouds in Chromium only: try orbiting (it keeps moving a little after a drag), zooming, changing frames, the mesh/points switch and reopening.
- **Lazy tooltips** (`src/components/LazyPopover.jsx`, the commit lists' rows): checked in Chromium only. Check in Firefox and Safari that a tooltip created under the pointer closes when it leaves, and on a real touch screen that tapping a tag shows its tooltip.
- **Recording viewer** (`src/viewers/rerun/`, prototype). The 3D cameras are synced by polling: Rerun's JS API has no camera event, so while people use a viewer, `CameraSync` (`sync.js`) reads its blueprint's `EyeControls3D` every 60 ms and writes the other's whole blueprint with `setBlueprint()`. With CPU rendering (SwiftShader) a `setBlueprint()` takes ~180 ms, so the follower lags a few frames: measure it on a GPU, and ask Rerun for a camera event or a partial blueprint write if it's not smooth. Views are paired in order, not by what they show; layouts people rearrange in one viewer aren't copied. Checked in Chromium only (SwiftShader and a real GPU through xvfb): try Firefox and Safari, and a 100 MB+ recording with two viewers (each `memoryLimit: '1500MiB'`). Upgrading `@rerun-io/web-viewer` (pinned) can break what `sync.js` relies on: `getState()`'s shape, `setBlueprint` replacing the whole blueprint, `EyeControls3D` written while people drag, the "No transform path" text of a 3D view's report, `viewContext().latestAt`. The docs' picture `commit/recording` is a stand-in (`docs-media/standins/make.py`): a capture on the demo needs a real device scale factor of 2 (a headful browser with `--force-device-scale-factor=2`), and the demo's snapshot recomputed so its runs have *recording.mcap*.

### Accessibility
- Re-run: a seeded server (`docs-media/seed.py`, e.g. `--story docs-media/tests/fixture/story.yaml` and `--project software-quality`), then `@axe-core/playwright` over the app's routes (`src/route_paths.js`) and the commit page's views (`?selected_views=`). `e2e/accessibility.spec.js` checks the rules fixed (landmarks, names, lists, links in text, contrast, the sidebar's roles, tabs and their panels) on a few pages of the mocked API, light and dark: add a rule there once it's fixed everywhere. `AXE_ALL=1 npm run e2e -- accessibility` lists all of them on those pages.

### Code, tests and dependencies
- Tests' order and load (November 2026, with shuffled runs: `npm test -- --run --sequence.shuffle --sequence.seed=N`,
  and busy processes alongside). `ParallelCoordinates.test.jsx` ("offers a menu per axis") failed once with 12 busy
  processes on 4 cores: "Hide", clicked in a menu that was closing, did nothing. The test now opens the menu again for
  each step, but the failure didn't reproduce in 12 runs before or after the change: the cause is likely, not proven.
  Other tests click in Blueprint menus while they close. [S, no change]

## Waiting

### Accessibility
- **Popover targets with `aria-haspopup`/`aria-expanded` on a role-less `div`** (`aria-allowed-attr`): Blueprint `Select` wrappers (the commit bars' batch picker, `SelectBatches.jsx`) and `DateRangeInput` (commits list). Upstream: `popoverTargetProps={{ role: 'combobox' }}` doesn't do, `PopoverNext`'s target props set `role` back to undefined (Blueprint 6.4). `MultiSelect`s are fine, they set the role themselves.

### Code, tests and dependencies
- jsdom 28 -> 31 needs Node 22.22+ (SIRC's GitLab runners have 22.14, see **To fix**).
- @babel/core 8: wait for babel-plugin-react-compiler to support it (1.0.0, still the latest in December 2026, depends on `@babel/types` ^7.26). A green build doesn't prove it works: with @babel/core 8.1.9 the compiler doesn't fail, it silently optimizes less. Over the 360 `.jsx` files of `src/` (without tests), 309 files get compiled output instead of 348 with Babel 7, with 566 `CompileError` events instead of 61. Compare those counts before upgrading.
- **OpenSeadragon 6.2** (still unreleased on 2026-12-22: npm's latest is 6.1.1, its changelog says "in progress"): faster tile loading, less work per frame, retries failed tiles. Upgrade when it ships (`drawer: 'canvas'` gets the speed-ups too). It has breaking changes: the default control buttons become `<button>`s, and changing `DEFAULT_SETTINGS.navImages` globally throws.

## Known limits

### Pages and viewers
- Tiles' covers (`layouts/cover.js`) read names in English: a project whose images are called otherwise gets its first
  image that isn't the reference's everywhere, or writes `cover: true`. Rows have thumbnails only when *qaboard.yaml*
  declares images, not for media that runs log. A tile shows the middle frame, its card the last one.
- **An option of the View options lists the values of every visualization that uses it**, also those hidden: with
  `a/:frame.png` hidden and `b/:frame.png` shown, frames only `a` has are offered, and cards show the closest one.
  [S, behaviour]
- **The charts of a metric over commits leave out early extreme values only** (`rangeWithoutEarlyOutliers` in
  `webapp/src/evolutionAxis.js`): at most the first 5 commits shown, when the others would have less than a fifth of the
  height. A spike later on still flattens the rest, on purpose: it's what people look for. [S, behaviour]
- "How far apart" in the image viewer is the mean difference of the displayed views (8-bit, at screen resolution), not
  of the files: a guide, not a bit-accuracy check. Images with another aspect ratio than the anchor's are compared at
  the same width, so their bottoms don't match. [M, behaviour]
- **The image viewer's target and aggregations** (December 2026; `comparedAs`, `diff.aggregation`, a run's
  `view.images.compare` / `target` / `diff`: `webapp/src/viewers/images/askedView.js`). Knowingly left:
  the aggregation (largest, RMS, mean) only applies to the Absolute method, from the server's tiles: the other methods
  compare the displayed 8-bit colors, which average when zoomed out. With a target, the side panes are tiles
  (`tiles.jsx`): no values written on their pixels, no levels from the server, and none of the three panes uses the
  server's value differences (`diff_values` is off): 16-bit and raw images are compared as displayed. With several
  references together, the menu doesn't offer the role (a target set before, or by the run's view, shows each tile's
  difference with it, without "which is further"), and there is no target per reference. A run's `view.images.diff`
  is given whole (run_view merges `images` one level deep), and the mode a target opens on (`difference`) doesn't wait
  for the run to have the file. [M, behaviour]
- **Tiles from the images' values** (the image viewer's levels and difference from the server, December 2026:
  `backend/backend/api/value_tiles.py`, `webapp/src/image-viewer/serverTiles.js`). Only for two images of the same
  size, not in the tiles of more than two images (n-way), not in the `qa mcp` app (its tokens are refused there).
  Computed in the web server's processes: zoomed in past 1/16 they read the decoded image (memmapped); further out,
  from copies reduced by 16 kept in the image cache. For two 200-megapixel 16-bit RGB images (4 cores): decoding each
  the first time, ~2 s uncompressed, ~7 s with deflate; then reducing them, ~0.3 s each, ~0.8 s for their differences
  (in 4 threads); then 3-30 ms a tile (a levels PNG: ~10-30 ms). Many users dragging sliders on many images would
  want their own service. Every tile is an API request: with `limits.requests_per_minute` set low, a few views reach it (they're
  not in `UNCOUNTED_PATHS`). The levels' tone ignores alpha, and float images whose max ≤ 1 are taken as 0-1.
  Integers of more than 16 bits (raws read by cde in 64 bits) are scaled by the bit depth their reader's metadata
  gives, else by the fewest usual bits that hold the largest values sampled. The levels are a scaling of the values:
  images a site's own image server shows (`image_servers`' other endpoints, e.g. raws it renders into RGB) get none
  (`levelsFromValues: false`, `run_image_urls`), so their adjustments stretch 8-bit steps. Rendering them the same way
  (e.g. with the site's converter, with an exposure) would give them levels. Their value differences still come from
  the server: those of the raw values, shown over the image server's rendering.
  Also: 8-bit images get them too (no 8-bit steps to fix, but their difference shows changes the display rounds the
  same; decoding a 200-megapixel JPEG fills ~600 MB of the image cache); zoomed in past 1/16 on a big image, every tile
  of the difference reads the files' rows (a level reduced by 4, cached, would answer most zooms); the tiles are kept in
  the browser's cache by `Cache-Control` and the files they come from are immutable only by convention; palette PNGs
  are compared by index; the mask of where values differ is drawn again and sent to the GPU at each frame of a move,
  like the two images (fine at screen sizes). [M, perf]
- Run Tests / Tuning runs the JavaScript of the values to try as soon as it's in the form, also someone else's ("Start
  from a previous batch", Everyone's), in a worker with an opaque origin (`components/tuning/code_runner.js`). Safari
  still sends the session's cookies from there with `credentials: 'include'`: the API's answers can't be read
  (`Access-Control-Allow-Origin: *`) and writes are refused (`Origin: null`), but a GET is made as the person. [S, no change]
- **Old plotly figures**: plotly.js@3 dropped deprecated attributes. `src/components/PlotlyPlot.jsx` upgrades string titles and `titlefont`, but figures with other removed attributes (`bardir`, `annotation.ref`, `autotick`, `heatmapgl`/`pointcloud` traces...) may render differently. Extend `upgradeFigure` if users report it. plotly.js@4 (November 2026) also changed: Mapbox traces are upgraded to MapLibre's, but not splom axes (matched by default), overlaying axes (`tickmode: 'sync'` by default) or colors (see "plotly.js 4 colors" below).
- **plotly.js 4 colors in users' figures**: 4.0 parses colors with culori: `rgb()`/`rgba()` with 0-1 fractions read differently and `hsv()` is rejected. `upgradeFigure` (`src/components/PlotlyPlot.jsx`) converts Mapbox traces but not these colors: normalize them if users report plots with wrong colors.

### The app of qa mcp
- **`qa mcp` and the app can be of different versions**: the app is the server's (`/mcp-app.html`), the tools are the
  `qa` that was installed. The app shows answers it doesn't know as text and falls back when a tool is missing, but
  nothing tests an old `qa` with a new app. With `npm start` there is no app until `npm run build:mcp-app`. The file
  is asked for without a token: a proxy that wants a login for the web app's files hides it, and the tools come
  without an app. [M, MCP]
- **`read_output` is listed to models by clients without MCP Apps** (they ignore `_meta.ui.visibility`). Its text says
  to call `look_at_output` and the files are only in `structuredContent`; a client that hands that to the model puts
  up to 8 MB in its context. No client capability says reliably that a host renders apps. [S, MCP]
- **The image viewer streams only where the frame reaches QA-Board**: not from servers on plain HTTP under an HTTPS
  host, nor in hosts that ignore the domains the app declares (`_meta.ui.csp`). There: the images sent to the chat,
  at most 2048 px. The values written on pixels are the display's, 8-bit, never the image's own. [M, MCP]
- **A token for images per image opened** (`tokens.mint_for_images`): a row each in `tokens`, deleted by the jobs
  worker a day after it expires (`tokens.clean_up`; batch tokens stay, CI jobs' go after 90 days). It is in a tool's
  answer, that hosts may keep with the conversation: two images for an hour. Not tried on a real image server from a
  chat client, only on the tests' fake one. [S, Backend]

### Performance
- **In-app clicks** (December 2026; `npm run bench` only measures page loads). React shows what a `lazy()` component loads 300 ms after its `Suspense` placeholder at the earliest, even when the code arrives in 30 ms. So pages, the run cards' viewers and Monaco load with `loadable()` (`src/utils/loadable.tsx`: our placeholder, shown until the code is there; the two main pages are fetched when idle), and the commit page's views share one boundary that stays (`CiCommitResults.jsx`). First open, 50 Mbit/s: Logs 400 -> 250 ms, Tuning analysis 390 -> 190 ms, Test lists 330 -> 80 ms, a card's text viewer 300 -> 30 ms after its placeholder. Use `loadable()` rather than `lazy()` wherever a new `Suspense` boundary would show: other `lazy()` left are behind a click (dialogs, popovers, the batches editor) or in views (`Plot`, logged media's tables). Left: a commit already in the cache takes 220-300 ms to show from the list, all of it rendering (1000 runs; 120-150 ms the second time), with no single hot spot in a profile.
- Measured in October 2026, not worth changing: the IndexedDB restore (4-13 ms with 600 projects; restoring before the first render delayed the first paint), lazy-loading the command palette (Rolldown splits the modules it shares into chunks that are still preloaded), lazy Home/Explore (`/` shows 200-500 ms later), `@popperjs/core` (Blueprint's `Tooltip` needs it), debouncing `TuningForm`'s saves to localStorage (under 0.1 ms per keystroke with 50 kB of preferences, 30 ms with 2 MB). `qs` stays: `src/selection.js` relies on nested keys (`compare[1][commit]=b`).
- The commit page's chunk (`CiCommitResults`, 59 kB gzip in late November 2026), if it needs to shrink again: `ViewOptionsPanel` + `SidePanel` (30 kB raw, shown on results views), `LegacyExportPlugin` (9 kB, until it's removed).

### Accessibility
- Inputs' tiles stay reported (`label-content-name-mismatch`): their name is the file's, short to hear and to say, and the rest of their text (runs, folder, *file missing*) is their description.
- The benchmarks table's scroll area isn't focusable itself (`scrollable-region-focusable`), the treegrid around it is: ↑ ↓ Home End move the selection, Page Up/Down scroll the rows. axe still reports it.

### Code, tests and dependencies
- oxlint: `correctness` and the few other rules turned on are errors, there are no warnings. Next candidates, by violations (`npx oxlint -A all -W <rule>`, November 2026): `no-unmodified-loop-condition` (3, false positives: changed in callbacks), `unicorn/no-array-reverse` (8, off: its fix, `toReversed()`, needs Firefox 115 and Vite 8's default build target is Firefox 114; our `reverse()` calls are on copies), `no-extra-boolean-cast` (29, off: `!!x &&` in JSX is deliberate). `no-autofocus` (inputs and dialogs users open) and `prefer-tag-over-role` (the image and video viewers' widgets) stay off, a few lines are disabled with a reason (`oxlint-disable`).
- Routes keep our own matching (`src/router.jsx`): `/:project_id+/...` can't be expressed with react-router's or TanStack Router's patterns.
- New files in TypeScript (`.tsx`); `npm run typecheck` already runs in CI.
- Stay as they are: date-fns 2 (Blueprint's datetime and react-day-picker 8 need it, our `en-US` locale must be theirs), `history` (`src/router.jsx`'s browser history, used outside React and by `unstable_HistoryRouter` in tests), path-to-regexp 1 (react-router@5's matching, project configs rely on it) and 6 (`src/utils/dynamicOptions.js`'s `parse`/`compile`: from 7 there are no regex groups like `(.*)`, which project configs use; v1's `compile` encodes `/` and validates values, so it can't replace v6 as is).
