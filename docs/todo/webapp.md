# To do: web app

What each section means: [README.md](README.md).

- **Performance**: measure with `npm run bench` before and after (`BENCH_OUTPUTS=5000 BENCH_COMMITS=1000` magnifies). On a
  busy machine its `cpu` column (main-thread time) varies much less than `time`.
- **Accessibility**: `e2e/accessibility.spec.js` checks the rules already fixed. Fixed everywhere means a rule there.
- **Dependencies**: last reviewed in November 2026 (`npm outdated`, `npm audit`).

## To fix

### Tests
- **jsdom 30 and later** (we have 29.1): faster still, but 16 tests fail with 31.3. It has `matchMedia`, so the sidebar's tests
  see a narrow window (1024 px), and `toHaveStyle` reads CSS variables and `style` differently. [S]
- **Each test file loads Blueprint again**, 3,500 small files: setup and imports take more of the suite's time than the tests.
  Bundling it once (`test.deps.optimizer.client`) needs React in the bundle too, without two copies of it. [M]

### Pages and viewers
- **The parameters table of Run tests** (`components/tuning/ParametersTable.jsx`): [S each]
  - Search automatically gets nothing from the parameters the project describes: neither names, ranges nor options.
  - Values refused are shown, not announced: no `aria-invalid` on the cell, no live region. The second step's tick stays green.
  - While the project is asked again (a structural parameter changed), what it refuses disappears, and Start is enabled.
  - Many configurations with a value each: the line under the table lists them all. Show a few, then "and 27 more".
  - `closest_name` compares with every name at each render: slow over ~5,000 parameters with several unknown rows.
- **Images of runs stored on their side** (EXIF orientation) can miss tiles or be mirrored: Cantaloupe 5.0.8 doesn't apply 2, 4, 5 and 7, ignores PNGs', and
  answers 400 for some tiles of 6 and 8. Inputs don't use tiles then (`thumbnails.is_upright`): do the same for outputs. [S, behaviour]
- **Crops open the whole input** (`src/inputs/CollectionPage.jsx`): a collection member about a region opens the input in the viewer without outlining the region; show it there as a read-only region. [S, behaviour]
- **The home of a project that doesn't exist, or that people can't see, stays blank** (`/dev/nope`): its requests answer 403, and nothing says so.
  Its other pages do ("You don't have access to dev/nope", `NoProjectAccess`): `src/runs/ProjectHome.jsx` should too. Seen in the three browsers. [S, behaviour]
- **Runs that diverged** (`data.not_finite`, sent by `start_run()`): only the Runs page and its sort know them. The commit
  page's metrics, Trends and `qa mcp` still take the last finite value as the run's result. [M, behaviour]
- **The commit page's header** (December 2026, reviews by four personas), left to do:
  - At 200% zoom, the end of a row's ⋯ menu can be below the window (its submenus can't scroll with it: Blueprint renders
    them inside).
  - The batch selectors' list has no name for screen readers ("selectable options"), nor a hint of Ctrl+Enter. The pickers
    are in Blueprint's `aria-live="polite"` overlay: to try with a real screen reader, results may be read at each keystroke.
  - The rows of references that aren't compared have no star or crown, and fewer items in their ⋯ menu (files, batch).
  - On other commits, references named after their batch are called "9f5dcb0 · denoise strength 2": cut, they read the same.
- **Metrics**: labels as real values, metrics of several numbers.
  Accepted: steps 6 and 7 of [docs/rfcs/metrics.md](../rfcs/metrics.md) are left. [L, behaviour]
- **First results sent from a laptop**, two commits on `main`: the second is compared with itself ("the same runs as new"),
  not with the commit before it. [M, behaviour]
- **Trajectories**: the viewer draws them as in the files. evo and others align the estimate with the ground truth before they
  measure an error: a gap people see may not be in the metric. An **Align** switch would tell. [M]
- The Quality page shows how much metrics move between commits, not the spread that benchmark files report for the same
  code, a better hint for a tolerance: `benchmark_metrics()` knows it and doesn't send it. [M, format]
- **The Summary shows medians of metrics that add up** (`aggregation: sum`, e.g. failed tests): Trends and the lists of commits
  sum them. Its picks, and Trends', are lost on reload, unlike the tables' (`?selected_metrics=`). [M, behaviour]
- Since Together is the default, each stacked reference that stays ticked loads all its runs (slow for commits with
  thousands of runs), and adds one or two tiled image viewers per run card: past a handful of references, the page gets
  slow. Loading only the runs matched to the cards shown would help. [M, no change]
- **The commit page's header, what's left of its reviews** (December 2026, by people's workflows). Several references: colors repeat from the
  6th; the "≠ parameters" tag doesn't say which parameters before its tooltip; milestones say when they were saved in the column of
  the commits' dates. Keyboards: many Tab stops before the results (rows as one stop each, with arrow keys, or a skip link);
  Blueprint's menus ignore ↑ ↓, in the whole app. Phones: with several references a row shows a few letters of its
  commit. [M, behaviour]
- **Names of results cut in the middle** (`SideLabel.jsx`) are two boxes: text copied from the Summary or a card's matrices has a line break in long names. [S]
- **Phones, what's left** (December 2026; pages fit 412 and 320 px wide since then: the sidebar opens from a menu button, `max-width: 640px` rules in `App.css`, `layout.js`'s `Section`, `TableScroller`, `metrics.jsx`). The commit page's **View options** open from a floating button at the bottom, as a sheet (`SidePanel.jsx`, no rail on phones); the commits list's and Trends' bars (`AppNavbar.jsx`) fit one row down to 360 px (search and filter are an icon that opens over the bar). Compact commit rows are two lines under 480 px of list (grid areas in `CommitRow.jsx`), without the copy-hash button. The commit page's header drops the commit's message (its branch, or why it's there, stays) and its milestone, link, reload and "+ Reference" buttons on phones, its ≠ tags too (the row's ⋯ menu saves milestones), and the batches' names (never how many runs failed): a second row per side would need the pages' top offsets to follow it. Wide metrics tables scroll in their box at every width (`TableScroller`). Plotly figures have no mode bar on phones (`plotConfig` in `PlotlyPlot.jsx`); figures that set a width in pixels in their layout (users' Plotly JSON) are still cut at the card's edge. Touch targets under 32 px are left in the commit page's header (the sides' names, 22 px; the batch pickers' carets) and the failed runs' list (a tag's menu caret, the locate button). The feedback button floats over the bottom right of drawers (What's new). Run cards clip what's wider than the screen on phones (`overflow-x: clip` in `App.css`, so logged media's timeline still sticks): content that needs it should scroll in its own box, like `TableScroller`. Not checked on a real phone: iOS Safari (OpenSeadragon's cooperative gestures, `touchFirst` in `image-viewer/comparison.js`, were only checked with Chrome's touch emulation), the feedback button over cards' bottom right. To look: the dev server (skill `dev-server`) and a Playwright context with `devices['Pixel 7']`; `minimum-scale=1` (`index.html`) keeps the layout viewport at the phone's width, so check `window.innerWidth` stays the device's: a page wider than the screen used to zoom out, and turned the phone rules off.
- **Image viewer, full screen: zooming keeps the empty bands** above and under the images (their panes keep the images'
  aspect ratio, `pane_height` in `ImageViewer.jsx`). The video viewer's panes grow with the zoom since December 2026
  (`viewers/videos/layout.js`). Here OpenSeadragon owns the zoom, and synced viewers and tiles must follow. [M, no change]
- **Metrics diff, metrics with `change: absolute`**: the strength of a cell's color still comes from the relative change
  (`strength` in `ColumnsMetricImprovement`, `components/tables.jsx`), and so does what counts as the same (1%,
  `change_direction` in `utils/compare.js`): their unit has no scale to color by until metrics say which change matters. [S]
- **Logged series**: the Smoothing slider is under **Log scale** (`viewers/series/SeriesOptions.jsx`): Blueprint's sliders
  are at least 150px wide, like the point clouds' was. [S, no change]
- **Runs page, from two reviews**: a constant series (a fixed learning rate) is drawn on an axis from -1 to 1, and reads as 0. The
  panel's Configuration doesn't show the other run's when two are compared. [S each, behaviour]
- **Runs page: excluding by a metric does nothing, silently** (`-val/mAP<0.5`): filters only read parameters, and the page only says
  so when nothing matches (`MetricFilterHint`, `runs/notices.jsx`). [S, behaviour]
- **Tuning analysis ranks by `compute_time`** and asks which way is better, in projects without main metrics, when others have a known
  direction (`keyMetrics.js`, `metricDirections.js`). The commit page also says "doesn't know" where the Runs page guesses. [S, behaviour]
- **Local batches read as the commit's author's work** in the lists of batches: the commit's title and "by <author>" come first, nothing says
  that the code had uncommitted changes. With **Hide the CI**, a commit shows a local batch's averages without its name. [S, behaviour]
- On a phone, the comparison's header doesn't name the batch, and cuts the reference's name. [S]

### Covers of runs
- **Behind some proxies, the covers of the Tiles and Rows layouts load whole images**: `layouts/cover.js` asks the image server for
  `/full/!320,320/0/...`, and a server behind a CDN answered 400 *Invalid size* to every size with a `!` (likely sent on as `%21`:
  not proven). The cover then falls back to the file itself, up to many MB each. `qa mcp` had it too, and now asks by width (`320,`). Do the
  same, with the height capped in CSS, or decode the size in the image server's delegate. [S, Viewers]

### Performance
- **JUnit reports still move the commit page as they open** (December 2026, layout shift around 0.11; other pages are under
  0.06, and 0.1 is "good"): the height of `JunitViewer` depends on how many tests failed, unknown until its file is read.
  The manifest could say it, or the server. [M, no change]
- **Images show 3 to 4 s after opening a commit's link** (December 2026, a public server measured from a cloud machine; "good"
  is 2.5 s). The commit, the run's manifest, `info.json`, then tiles are asked one after the other: sending the first runs'
  manifests with the commit would save a round trip. [M, no change]
- **First load, next** (December 2026, `npm run bench -- startup`): the entry is 10 files instead of 71, but the commit and commits pages still add ~15 each, half of them under 5 kB (they're asked for early, together, so they cost less). Then the API: `index.html` asks early for what doesn't depend on another answer (`earlyLoad.js`). Lists of commits still wait for the app to ask for the commits: their URL has the dates and the project's metrics. A page starts with 6-8 requests, and over HTTP/1.1 browsers send 6 at a time. HTTP/2 needs TLS: where a proxy in front of nginx serves it, both matter less.
- **Commit page polling**: refreshes send back the commit's ETag and keep their data on a `304` (`get_unless_unchanged` in `src/api/queries.js`): nothing is downloaded when nothing changed (2.3 MB per refresh for 5000 outputs before). The main-thread cost of a refresh didn't change measurably (55-70 ms in `npm run bench`, "commit page: refresh, nothing changed"), and the server still serializes the whole commit to hash it (`conditional_json` in `backend/backend/api/commit.py`). Next, if servers are busy: a cheap fingerprint from SQL, or the summary first (`with_outputs=false`), to answer `304` without serializing. The intervals (`pendingRefetchInterval`) could then be shorter for big commits.
- `src/api/queryClient.js`: TanStack's persister dehydrates the whole cache on every cache event (we skip writing when nothing persisted changed, not the dehydration). Each output card people have seen adds 2 manifest queries (those not seen yet add none), so it grows as they scroll through the Visualizations.
- **Blueprint's icons** (`blueprintIcons.js`): both sizes are registered for every name (`blueprint-icons` 55 kB gzip, of which ~20 kB is Blueprint's own code); only icons drawn at 20px or more need the 20px paths, about half of it.
- **Large inputs are sharp later when the image server's cache is empty** than when browsers downloaded the whole file: 24 MP, no network limit, a PNG
  takes 2.5 s instead of 1.2 s (1.8 s instead of 1.4 s for a JPEG at 100 Mbit/s). A preview shows meanwhile. Warm the cache when inputs are added, or make pyramids. [M, no change]

### Accessibility
- Small ones: the header's pickers without results are a `listbox` without options (`aria-required-children`, `HeaderPickers.jsx`); muted text on the version shown on a collection's page, light (`.qa-versions a[aria-current]`, 4.0:1, `color-contrast`); a link told apart only by its color on a project's Admin → Storage and Secrets (`link-in-text-block`).

### Code, tests and dependencies
- **Node on SIRC GitLab runners** is 22.14 (SIRC's site repository, `sirc/.envrc`), close to the minimum the toolchain supports (22.12). Move them to Node 24 LTS like Docker and GitHub Actions.
- Run the Playwright smoke tests (`npm run e2e`) in GitLab CI too. They run in GitHub Actions; the LSF runners need Chromium (`npx playwright install chromium` through the proxy, or use `PLAYWRIGHT_CHROMIUM_EXECUTABLE`).
- **One class component is left** (besides `ErrorBoundary`): `TofOutputCard` (`src/viewers/tof/`, three.js). Convert it when someone can check it visually. The upgrade to three.js 0.188 (December 2026) left it as is, so that before/after screenshots had one cause of change; they used synthetic frames and software WebGL. Its `PointerLockControls.js` is an old copy with a yaw/pitch rig that `setControls` relies on: three.js's own turns the camera itself.
- The React Compiler skips 36 components/hooks in 30 files (December 2026, `REACT_COMPILER_LOG=1 npm run build`, a line per reason; it was 60 in 53). They render as before, unmemoized. By cause: `'use no memo'` on purpose (10: `VirtualTbody`, `InputGrid`, `loadable`, the image and video viewers' panels; three of them are logged with another reason, before the directive is read), `finally` or a `try` without `catch` (10, mostly dialogs that save: `CollectionDialogs.jsx`, `CollectionPage.jsx`, `InputsPage.jsx`, `CheckFiles.jsx`, `Feedback.jsx`, `SecretsPage.jsx`, `FileBrowser.jsx`, `BatchPicker.jsx`, `RecordingViewer.jsx`), existing `useMemo`s it can't preserve (5: `metrics.jsx`, `runNames.jsx`, `OutputCard.jsx`, `useCrops.js`, `RegionsTriage.jsx`), libraries it won't touch (4: TanStack Table/Virtual in `JunitReport`, `BenchmarksReport`, `TableView`, `EvolutionStrip`), conditions inside try/catch (4: `useLogTail.js`, `LegacyTuningForm.jsx`, `ExportDialog.jsx`, `analysisPanel.jsx`), `import()` (1: `RecordingViewer.jsx`). Check these before turning them on, memoizing could make them stale: `Profiles` in `analysisPanel.jsx` reads the viewer's zoom from its controller as it renders, `ParametersTable.jsx` numbers its rows from a module counter as it renders, `VideoCompare.jsx` (an arrow function as a default value) renders the `'use no memo'` panels. Rewrite the hot ones (`OutputCard.jsx`, `metrics.jsx` on the commit page) when profiling shows them; revisit the rest with newer compiler versions.
- styled-components is in maintenance mode: prefer CSS modules for new code. The v5 prop-forwarding layer (`StyleSheetManager` in `src/App.jsx`) is gone: new styled components must use transient props (`$isExpanded`, checked by `src/__tests__/styledProps.test.js`).

- **Experiments and their reference**: the page picks an experiment's previous runs when it opens (`comparison/defaultReference.js`). Picking
  another batch of the commit in the header keeps that reference, the other experiment's: it could follow. [S, behaviour]
- **Trends** has nothing for projects without CI batches: it plots the batch called `default`, commit after commit. An
  experiment's best run over time would fit them. [M, feature]
- The experiments' tree on the Runs page follows the dates, whose runs and the status, not the text filter: the server
  reads runs one by one for it. [M, feature]

## To decide
- **Runs started from code are compared with an arbitrary run of a sweep**: all share their input, so `lr=0.002` is compared with
  the closest settings, `lr=0.003`, and its card says "+326%". The cards don't say it was one of several (`describe_match` in
  `matching/ReferenceMatchTag.jsx`). Not comparing them when no reference run has the same settings would be more honest. The
  matching is shared with `qa gate` and `qa mcp` (`matching/match.js`, `backend/backend/compare.py`): decide for all. [M, behaviour]

### Pages and viewers
- **A value out of the described range can't be started** (Run tests / tuning): the description may be wrong or late, and people
  tune to find where things break. A warning, or "Start anyway"? [S]
- **The runs a tuning starts are counted twice**, by `qa batch` and `count_partial_runs` (`components/tuning/params.js`): where they
  can't agree the form says "up to". Ask `qa batch --list` for the count instead? It takes the time of a `get_group`. [M]
- **The commit page's "At a glance" box moves the results down when it arrives** (`pointOfView/PointOfView.jsx`): the page
  shows without waiting for it, on purpose. Waiting with the reference (`useIsOpening`, up to a second) would keep the
  page still, and show the results later; keeping its room empty meanwhile would be wrong when there's nothing to say. [S]
- Tables, two ways: logged tables (`viewers/media/TableView.jsx`, their cells can be images) have their own table and matching
  of rows, from before the CSV viewer's AG Grid (`viewers/csv/CsvTable.jsx`). One could show both, with the tolerance and the
  columns' filters. [M, refactor]
- CSV files: a band around the reference's curve for the `tolerance`, with where the new one leaves it first; and whether runs
  started from code show their CSV files without *qaboard.yaml*, like their plots (`runView.js`). [M, feature]
- Plots compared: heatmaps and confusion matrices are only side by side, a third plot could show their difference (like the
  image viewer's). A table compared with several references only shows side by side. [M, feature]
- Several references together (the image viewer's default once two references are stacked, "One at a time | Together"
  after the reference tabs, November 2026): only the image viewer, plots and the metrics show them; every other viewer (videos,
  text, benchmarks, flame graphs...) still compares with the selected reference only. [L, behaviour]
- Image viewer: the tags with the sides' names ("new", "main") cover the image's top-left corner, at the default zoom too
  (December 2026): a defect there is hidden until you pan. Either a strip of names above the images (about 22 px per card, and
  side by side, wipe, difference, several references and full screen each place their images from the stage's top), or tags
  that fade when the pointer comes near (nothing on touch screens, nor in screenshots). [S-M, behaviour]
- **A gate rule limited to the tolerance** (`max_regression: tolerance`): the gate only says "within tolerance" today, because a
  commit can declare its own. Such a rule would read the owners' only (`project_settings.metrics`). Worth it? [S, behaviour]
- Tuning: what describes the input, not a parameter (`input_like` in `webapp/src/components/tuning/analysis.js`,
  December 2026) is guessed: names like `roi`/`crop`/`bbox`/`region`, or values other than numbers each used by a
  single test. Left: no way for a project to say it (a qaboard.yaml list of parameters, or of input settings), so a
  batch on one image with many command lines still shows as a tuning.
- **Constraints in `qa optimize`**: Optuna 5's `trial.set_constraint()` would allow "best quality with runtime under
  X", in every run or on average (`qaboard/optimize.py`, the config, the report). Today it's a cost, `loss: relu_shift`,
  `reduce: max` and a big `weight` (docs: *The worst run, and limits*): it needs a well-chosen weight, the report doesn't
  say which evaluations respect the limit, and it doesn't work with `pareto: true`. 2-3 days.
- **Feedback** (`src/feedback/`, December 2026): see whether people use it, from the usage events `feedback_open` (with `via`: button, cheat-sheet, command-palette) and `feedback_sent`, and how many hide the button (`feedbackButton` in their preferences). Not done yet: **screenshots** (the most useful part of a bug report; they need a place to keep files, the audit event's `meta` isn't one), and an **inbox for the admins** (feedback is an audit event: read in emails and **Admin → Audit log**, gone after `audit.retention_days`, with no "done" status). Check on staging that the button doesn't cover controls at the bottom right of pages: fixed bars leave it room with `padding-right: var(--qa-feedback-room, 0px)` (the tuning form's does).
- Tuning ideas: a Pareto frontier that accounts for noisy metrics, and initial guesses (e.g. clustered from past runs) for the Bayesian optimization.
- **Point clouds, next**: picking a point for its coordinates and values (a GPU picking pass: raycasting millions of points is slow), LAZ files (laz-perf, WebAssembly), distances with several workers (2 clouds of 5M points against a ground truth of 5M: ~17 s of computing in one worker in Node, ~25 s in headless Chromium), and an option to read every point of clouds over `MAX_POINTS` (`pointcloud/cloud.js`). Frame times were only measured in headless Chromium, where WebGL runs on the CPU (`e2e/perf/pointcloud.bench.js`): measure on a GPU.
- **Flame graphs on a canvas**: d3-flame-graph 5 still renders SVG recursively, so `viewers/flamegraph/profile.js` drops narrow and deep frames. Our own canvas renderer, like `viewers/parallel/`, would lift those limits (3-4 days).

### The app of qa mcp
- **Starting and changing things from the app** (`docs/rfcs/mcp-server.md`, "third version"): a batch or a tuning, milestones, annotations,
  archiving. They are links to the web app: `qa mcp` only reads, with tokens that can only read. Doing it in the chat needs the
  `act` scope for chat clients, and a confirmation that a model or a host can't give in the person's place. [L, MCP]
- **What still only opens in the web app**: point clouds and trajectories in 3D, recordings, HTML reports (they'd run in a frame that hosts
  don't allow), files over 4 MB. And small versions of the inputs in the Inputs table: the server has them (`input_previews`). [M, MCP]

- **Fields of numbers in the image viewer's other places** (`webapp/src/viewers/fields/`): with several references, only the one compared
  shows (the image viewer's `numeric` isn't in its tiles, `tiles.jsx`). No row and column profiles nor histogram: the analysis panel is off, its
  *Image values* would work with `getImageAnalysis` from the fields' worker. Fields aren't covers in the Tiles and Rows layouts. [M, behaviour]
- **The colors of fields are each card's**: two runs next to each other don't have the same scale unless people type it, and stepping along
  time changes it, since it comes from the step shown. A page-wide or file-wide scale needs every file, or every step, read. [M, behaviour]

## To check

### Pages and viewers
- **A link to a run (`&run=1`) that loses its run** on a loaded machine: reported once from the e2e test `j and k go from run to run`
  (`e2e/attention.spec.js`), as "a card is the current one, then no card is". Not reproduced in December 2026: with 4 workers, 70 loads of the link
  right after typing in the filter, 30 of them with the CPU slowed 4 times, all kept their run; nor when the commit, the reference or the project
  answers late. What does fail that way is the test's step before: it looked for the current card after typing in the filter, which hides
  the runs 200 ms later. It's fixed: if the test fails again at the link, it's the page. [S]
- **`e2e/accessibility.spec.js` can miss a violation**: when axe can't tell (`incomplete` in its results), the page passes. The milestones picker's link,
  told from its text by its color alone, failed most times and passed twice in CI, before it was underlined. Without the underline today, axe never
  reports it (`elmPartiallyObscuring`): not the time it's given, nor the list loading late. List what is `incomplete` on each page, and decide what to do with it. [S]
- **Commits page**: `from=2026-09-17` showed 9/18 while `from=2026-09-10` showed 9/10: a time zone off-by-one?
  Not reproduced. The URL is read as local days (`date_range_from_query`), and the picker now reads typed dates in
  the browser's locale (`parse_local_date`, it used `new Date(str)`, US order only). If it's seen again, note the
  browser's locale and time zone.
- **Check the viewers on staging after the state migration**: images (OpenSeadragon/IIIF, auto-ROIs, crops), ToF point clouds, SLAM, flame graphs, bit-accuracy trees, the tuning forms. They now fetch files with TanStack Query and `fetch` instead of axios, and most were rewritten as function components. Unit tests cover their logic, not their rendering. The ToF viewer also draws on demand since October 2026, checked with synthetic point clouds: `e2e/tof.spec.js` changes frames and switches to points in the three engines. Try orbiting (it keeps moving a little after a drag), zooming and reopening.
- **Lazy tooltips** (`src/components/LazyPopover.jsx`, the commit lists' rows): hover and an emulated tap work in Chromium, Firefox and WebKit (`tests/realworld/browsers`). Never tried on a real touch screen: that tapping a tag shows its tooltip.
- **List of events** (`src/viewers/events/`): checked with made-up missions and the log of two simulated Nav2 runs, its columns (`subgrid`) in the three engines too. Try it on a real robot's log, and with a screen reader.
- **Recording viewer** (`src/viewers/rerun/`): loads, syncs and follows events in Chromium, Firefox and WebKit, with CPU rendering (`e2e/recordings.spec.js`, `E2E_BROWSERS`). Try a real GPU and Safari itself: the sizes in `files.js` (when it asks, what's too large) were measured in Chromium on Linux, with point clouds, raw images and JPEG images. In CI, `takeScreenshot` never answers (not reproduced elsewhere, cause unknown): after 5 s `aspectOf` (`sync.js`) estimates the view's shape. See if it happens in people's browsers. **S**
- **Images copied from Safari with display adjustments** (`image-viewer/viewPicture.js`): canvases' `filter` may do nothing there, and the
  picture would come without the adjustments the menu says it has. Never tried. [S, behaviour]
- **Safari itself, on a Mac and an iPhone**: the web app only ran in WebKit on Linux (Playwright's, `tests/realworld/browsers/FACTS.md`). What can differ there: which
  codecs play and which frame `requestVideoFrameCallback` says (`viewers/videos/syncedPlayback.js`: if Safari's badge says "Frame 42?" for H.264, it adds B-frames'
  delay like WebKit on Linux), sounds after a tap, WebGL's memory on phones, that commits are asked for once (`earlyLoad.js` skips the hints when `navigator.vendor` is
  Apple's), copying links and images, the keyboard over text boxes, pinching images. [S, with the devices]

### Accessibility
- Re-run: a seeded server (`docs-media/seed.py`, e.g. `--story docs-media/tests/fixture/story.yaml` and `--project software-quality`), then `@axe-core/playwright` over the app's routes (`src/routing/route_paths.js`) and the commit page's views (`?selected_views=`). `e2e/accessibility.spec.js` checks the rules fixed (landmarks, names, lists, links in text, contrast, the sidebar's roles, tabs and their panels) on a few pages of the mocked API, light and dark: add a rule there once it's fixed everywhere. `AXE_ALL=1 npm run e2e -- accessibility` lists all of them on those pages.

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

- **Fields of numbers** (`webapp/src/viewers/fields/`): files are downloaded whole, also for one time step of a large NetCDF file (HDF5 and
  Cloud-Optimized GeoTIFF could be read in parts, with range requests). Values are drawn as squares, whatever the grid's steps, and curvilinear
  grids by row and column. FITS: sky coordinates only for `TAN` without distortions; not fpack's compressed images. NetCDF-4: only HDF5's own
  filters (gzip, shuffle, szip). `.npz` files over 4 GB (zip64) are refused. 64-bit integers beyond 2^53 are rounded.
  When only one of two files says its unit, they're still subtracted. Zoomed out in the difference, a value only one side has hides the differences
  around it. [M, behaviour]
### Pages and viewers
- **Binary files** (`webapp/src/viewers/binary/`, `qaboard/binary.py`): guesses come from the values, so flat, noisy or tiny images aren't found,
  a width can be taken for its double or half, and a periodic signal whose period divides the file looks like an image. A readable byte
  before a text joins it ("jversion"). Files over 16 MB (a model) or not read whole (a page) are compared at the same addresses: bytes
  inserted in them make the rest look different. Files over 512 MB are never read whole in a page. RAW14, bit fields, pointers and structs inside structs
  aren't read. ZIP64 archives' entries aren't listed. [M, behaviour]
- **Inputs shown by an image server** (`webapp/src/inputs/pictures.js`): a site's image server that turns an image by 180° or mirrors it can't be
  told from one that doesn't, so regions drawn on it would be in the wrong place: it must show the pixels as the file has them. Turned by 90° or cropped,
  the shape differs and nothing is drawn. TIFFs that Cantaloupe shows wrong keep their 1024 px preview (`is_plain_tiff` in `backend/backend/thumbnails.py`: floats,
  32 bits, CMYK, zstd, an EXIF orientation...), as do inputs in buckets, that image servers don't read. A folder's TIFFs are judged by its cover. [M, behaviour]
- **The reference branch's own commits** are compared with its latest one: the latest with itself, older ones with a newer one, so that changes
  read backwards. Decided in December 2026: not for now. Pick the commit before as the reference.
- **Projects that count failed runs** (`count_failed_runs` in their metrics settings) do in comparisons and the gate only: Trends, lists, emails and
  the Runs page still leave them out, since their numbers are aggregated in SQL and cached for everyone.
- **Local changes** (`components/LocalChanges/`): what differs between two runs' code leaves out what changed between their commits, and
  their unpushed commits: we only have patches, not the files. A version of the code without a saved patch can't be compared.
  Patches over 256 KB wait for a click. Which files matter is guessed from their names: a project can't say it. `/api/v1/runs` sends each run's list of
  changed files (up to 500), only to show the first ones.
- **Events** (`viewers/events/`): events of the same name and severity are paired however far apart, so a collision at 0:10 and another at 5:00
  are "in both" when they say the same. It says when it *was* once unfolded. A threshold would call slower runs' events new. Only numbers are
  ignored in texts: errors that quote a hexadecimal id are "changed" at each run.
- **The moment people pick** (`viewers/moment.js`): both recordings go to the same time, also for an event that both have at different times: "was at" is
  only a text. When the recordings only open one at a time, an event that is gone doesn't switch to the reference's: that would open it. Playing
  a recording doesn't move the plots' line. An *.rrd* without `log_time` nor another timeline of times doesn't move, and nothing says why. Videos, Plotly figures, CSV
  files and trajectories don't follow: we don't know that their time is the recording's.
- **Videos and plots by frame** (`viewers/videos/numbering.js`, `plotly/frames.js`): clips that start at different frames of a recording are
  compared from the start of their files, not at the same frame of the recording: `first_frame` only changes the numbers. The
  plots' line is where people clicked, it doesn't follow the video. Logged series don't go to a video's frame: their axis is steps.
  Nor do clicks on a video's plot saved as HTML. The metadata of an input is shared by all its runs: two tests that cut one
  input differently say it in their configurations or in what `run()` returns.
- **CSV files** (`viewers/csv/`): the first 64 MB are read (`MAX_BYTES`). Curves keep the lowest and highest value of 2,000
  steps, and zooming doesn't read more points. A table compares with one reference. The filter above the table is for up to
  200,000 rows; the columns' own filters have no limit. Sorting a million rows freezes the page for a few seconds. The columns' menus can't list values nor group rows: AG Grid sells these.
  200,000 rows; the columns' own filters have no limit. The columns' menus can't list values nor group rows: AG Grid sells these.
- **Signals** (`viewers/signals/`): Touchstone's noise parameters aren't shown, impedances aren't read (Z, Y values of version 1
  stay normalized), and the steps of a SPICE `.step` are one curve, without the values of its parameter. In the Tiles layout, a
  *.raw* file is still taken for an image.
- **Plots compared** (`viewers/plotly/`): side by side, ranges are aligned for the traces we can read without Plotly. Not for
  sums in histograms (`histfunc`), areas normalized with `groupnorm`, bars with a `base`, 2D histograms, or log radars and 3D
  axes. Figures with menus or sliders are side by side by default: their buttons only know their own traces. Figures saved as
  HTML can't be aligned nor merged. Results hidden by a click above the plot come back when the page reloads.
- Tiles' covers (`layouts/cover.js`) read names in English: a project whose images are called otherwise gets its first
  image that isn't the reference's everywhere, or writes `cover: true`. Rows have thumbnails only when *qaboard.yaml*
  declares images, not for media that runs log. A tile shows the middle frame, its card the last one.
- **An option of the View options lists the values of every visualization that uses it**, also those hidden: with
  `a/:frame.png` hidden and `b/:frame.png` shown, frames only `a` has are offered, and cards show the closest one.
  [S, behaviour]
- **The charts of a metric over commits leave out early extreme values only** (`rangeWithoutEarlyOutliers` in
  `webapp/src/commitLists/evolutionAxis.js`): at most the first 5 commits shown, when the others would have less than a fifth of the
  height. A spike later on still flattens the rest, on purpose: it's what people look for. [S, behaviour]
- "How far apart" in the image viewer is the mean difference of the displayed views (8-bit, at screen resolution), not
  of the files: a guide, not a bit-accuracy check. Images with another aspect ratio than the baseline's are compared at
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
- **The image server refuses names with a `%`**: Cantaloupe's web server answers 400 to any `%25` ("Ambiguous URI path
  encoding"). Browsers then show the file itself, when they can: not a TIFF or a raw.
- **What the video viewer can't warn about** (`viewers/videos/`, `backend/backend/videos.py`): a damaged file decodes to wrong frames
  that FFmpeg mostly doesn't flag (2 of 13 in our test), and QA-Board shows them like the others. HEVC and AV1 files don't say
  cheaply whether they're lossless: *may be lossy*. For H.264 and VP9, `is_lossless` reads frames at 3 places, not all.
- **Loops on videos with few keyframes** start again slowly (over 1 s with one every 300 frames, Full HD, software decoding): browsers
  decode from the keyframe before the loop. The docs say to write one a second. Keeping the loop's frames in memory would fix it. [M, feature]
- **The video viewer has no target** (`webapp/src/viewers/videos/`): it plays and compares two videos, so `target` on a
  visualization of videos does nothing, and the "vs" menu puts the file picked in the reference's place. It needs a third
  video in sync and a second difference. A run can't say what its videos open with either (`view.images` is for images, `view.videos`
  only numbers the frames), nor
  a visualization their difference's settings (`diff`). [L, feature]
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
- **`read_output` and `read_files` are listed to models by clients without MCP Apps** (they ignore `_meta.ui.visibility`). Its text says
  to call `look_at_output` or `compare_files` and the files are only in `structuredContent`; a client that hands that to the model puts
  up to 8 MB in its context. No client capability says reliably that a host renders apps. [S, MCP]
- **The image viewer streams only where the frame reaches QA-Board**: not from servers on plain HTTP under an HTTPS
  host, nor in hosts that ignore the domains the app declares (`_meta.ui.csp`). There: the images sent to the chat,
  at most 2048 px. The values written on pixels are the display's, 8-bit, never the image's own. [M, MCP]
- **A token for images per image opened** (`tokens.mint_for_images`): a row each in `tokens`, deleted by the jobs
  worker a day after it expires (`tokens.clean_up`; batch tokens stay, CI jobs' go after 90 days). It is in a tool's
  answer, that hosts may keep with the conversation: two images for an hour. Not tried on a real image server from a
  chat client, only on the tests' fake one. [S, Backend]

### Performance
- **Sorting a commit's runs moves their cards** (December 2026): they keep what people did in them, but browsers reload the frames they move (HTML reports,
  Rerun...) and forget how far one scrolled in what they move. `Element.moveBefore()` would keep both, once React uses it.
- **`j` on run cards** spends most of its time on layout, paint and scrolling: fewer renders won't make it faster.
- **What run cards still cost** (December 2026, 300 runs with a text diff each): Monaco, about 35 ms per card seen, and most of what `j` paints. Its
  options don't help (no minimap, rulers nor scrollbars: a third of the GPU layers, the same time). Cards that people scroll away from can't drop
  their editors: they'd lose their place in them. Nor can CSS skip them (`content-visibility`): it doesn't save time, and their viewers, told they
  aren't visible, stop following the others. Left: draw short texts and diffs without an editor.
- **In-app clicks** (December 2026; `npm run bench` only measures page loads). React shows what a `lazy()` component loads 300 ms after its `Suspense` placeholder at the earliest, even when the code arrives in 30 ms. So pages, the run cards' viewers and Monaco load with `loadable()` (`src/utils/loadable.tsx`: our placeholder, shown until the code is there; the two main pages are fetched when idle), and the commit page's views share one boundary that stays (`CiCommitResults.jsx`). First open, 50 Mbit/s: Logs 400 -> 250 ms, Tuning analysis 390 -> 190 ms, Test lists 330 -> 80 ms, a card's text viewer 300 -> 30 ms after its placeholder. Use `loadable()` rather than `lazy()` wherever a new `Suspense` boundary would show: other `lazy()` left are behind a click (dialogs, popovers, the batches editor) or in views (`Plot`, logged media's tables). Left: a commit already in the cache takes 220-300 ms to show from the list, all of it rendering (1000 runs; 120-150 ms the second time), with no single hot spot in a profile.
- Measured in October 2026, not worth changing: the IndexedDB restore (4-13 ms with 600 projects; restoring before the first render delayed the first paint), lazy-loading the command palette (Rolldown splits the modules it shares into chunks that are still preloaded), lazy Home/Explore (`/` shows 200-500 ms later), `@popperjs/core` (Blueprint's `Tooltip` needs it), debouncing `TuningForm`'s saves to localStorage (under 0.1 ms per keystroke with 50 kB of preferences, 30 ms with 2 MB). `qs` stays: `src/routing/selection.js` relies on nested keys (`compare[1][commit]=b`).
- The commit page's chunk (`CiCommitResults`, 59 kB gzip in late November 2026), if it needs to shrink again: `ViewOptionsPanel` + `SidePanel` (30 kB raw, shown on results views), `LegacyExportPlugin` (9 kB, until it's removed).

### Accessibility
- Inputs' tiles stay reported (`label-content-name-mismatch`): their name is the file's, short to hear and to say, and the rest of their text (runs, folder, *file missing*) is their description.
- The benchmarks table's scroll area isn't focusable itself (`scrollable-region-focusable`), the treegrid around it is: ↑ ↓ Home End move the selection, Page Up/Down scroll the rows. axe still reports it.

### Code, tests and dependencies
- oxlint: `correctness` and the few other rules turned on are errors, there are no warnings. Next candidates, by violations (`npx oxlint -A all -W <rule>`, November 2026): `no-unmodified-loop-condition` (3, false positives: changed in callbacks), `unicorn/no-array-reverse` (8, off: its fix, `toReversed()`, needs Firefox 115 and Vite 8's default build target is Firefox 114; our `reverse()` calls are on copies), `no-extra-boolean-cast` (29, off: `!!x &&` in JSX is deliberate). `no-autofocus` (inputs and dialogs users open) and `prefer-tag-over-role` (the image and video viewers' widgets) stay off, a few lines are disabled with a reason (`oxlint-disable`).
- Routes keep our own matching (`src/routing/router.jsx`): `/:project_id+/...` can't be expressed with react-router's or TanStack Router's patterns.
- New files in TypeScript (`.tsx`); `npm run typecheck` already runs in CI.
- Stay as they are: date-fns 2 (Blueprint's datetime and react-day-picker 8 need it, our `en-US` locale must be theirs), `history` (`src/routing/router.jsx`'s browser history, used outside React and by `unstable_HistoryRouter` in tests), path-to-regexp 1 (react-router@5's matching, project configs rely on it) and 6 (`src/utils/dynamicOptions.js`'s `parse`/`compile`: from 7 there are no regex groups like `(.*)`, which project configs use; v1's `compile` encodes `/` and validates values, so it can't replace v6 as is).
- **Recording viewer** (`src/viewers/rerun/`), what comes from Rerun:
  - It reads files over HTTP whole, and keeps them in memory. It reads *local* `.rrd` files in parts, from the browser's storage: when it does so for URLs (on its roadmap), larger files can open. Converting MCAP files to `.rrd` doesn't help today: larger, and no faster. If people have recordings that don't fit (usage event `recording_open`), `qa` can make a light copy for the page first (images compressed, fewer point clouds, the topics people look at), or a cut around each error: that opens faster too.
  - Out of memory while it reads a file (WebAssembly's 4 GiB), its code stops but `ready` stays true: `onWasmError` (`RerunPane.jsx`) says so to people. One MCAP of raw images opened at 1.1 GB although `files.js` offers only its download (`TRY_BELOW`).
  - Chrome can't read back more than about 500 MiB of blobs, all together: above 400 MB, or when it fails, Rerun downloads the file itself, without saying how far it is.
  - Once a card is closed, the browser frees its memory when it needs some, not at once: up to 3.8 GB while switching between two 500 MB recordings, then 2.7 GB.
  - Its JS API has no camera event: `CameraSync` (`sync.js`) reads a blueprint every 60 ms while people use it and writes the other's whole blueprint, so the follower lags a few frames until they stop. Views are paired in order, not by what they show; layouts people rearrange in one viewer aren't copied.
  - Upgrading `@rerun-io/web-viewer` (pinned) can break what `sync.js` and `RerunPane.jsx` rely on: `getState()`'s shape, `setBlueprint` replacing the whole blueprint, `EyeControls3D` written while people drag, the "No transform path" text of a 3D view's report, `viewContext().latestAt`, `getTransformGraph`'s matrices and `implicit_hierarchy`, `takeScreenshot`'s size, `ready` false after a crash, the 55° field of view, the collapsed time panel missing under 600 px. 0.47 writes 64-bit integers as text in JSON.
