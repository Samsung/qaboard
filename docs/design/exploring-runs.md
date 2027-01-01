# Exploring a commit's runs: what needs a look first

Status: being built, December 2026, in four pull requests (below). It implements steps 1, 2 and 4 of the proposal
"Sorting and exploring runs" (order and sections, navigation, densities). Not in this round: facet chips (3), similar
inputs (5). A tolerance per metric came later (`docs/rfcs/metrics.md`, step 5).

People open a commit's page with three questions: what broke, what moved, what can I skip. The page answered none: on
`dev/photo-suite` (70 runs, `tests/scripts/dev.py seed`) it is 31,000 px tall and starts with the *best* PSNR, on an image
identical to the reference's. From the Metrics diff, where the regressions are, nothing leads to a run's outputs.

## Principles
- **One classification.** `webapp/src/selectors/attention.js` says what changed in each run (`attention_of`: a kind, the
  change that decided) and which comes first (`compare_attention`). The order, the sections, the edges of
  tiles and rows read it. Nothing else decides what a regression is.
- **One order, one current run, for every view.** Going from Metrics diff to Visualizations, or from Cards to Tiles,
  keeps the filter, the order and the run people are on.
- **Every run says why it is where it is**: "PSNR −1.8 dB (−5%)", "misses its target ≥ 30 dB", "failed, like main".
  Once: a card leaves out what its section and its metrics' tags say, and says nothing of small or no changes.
- **Pipelines are first in their section, not before all sections** (`pipelines_first`). They have metrics of their own, which say
  what needs a look like other runs' do. Sections are ordered as if pipelines weren't pinned; without sections, they're before the runs.
- **Hide nothing silently.** Folded sections keep a header with their count and, for small changes, the largest one.
  When nothing needs a look, the page says so, and shows the runs.
- **Say only what we know.** "Same metrics" is not "identical": the page knows the files of the cards that loaded theirs.
  Nor do we say "within noise": we don't measure it. We say "within the tolerance", which the project chose (`docs/rfcs/metrics.md`).
- **Red is worse, green is better**, as in the Metrics diff and the cards' tags. Amber is for runs that miss their targets
  (`webapp/src/metrics/missed.js`), with a triangle: they worked. Failed runs differ by their icon and a
  darker red, not by another hue. Colors never speak alone: a word, a sign or an icon says the same.

## The kinds, in order
`failed` (new failures before those the reference has too), `missed` (they miss their targets, `docs/rfcs/missed-targets.md`: the
new ones first, then those that got worse), `regressed` (targets newly missed first, then by size),
`changed` (metrics without a better direction), `improved`, `area` (the reference run is about another area of the input: its annotation was redrawn since), `annotations` (they weren't scored against the same annotations: someone changed them since the reference ran, or the batches ask for others), `unmatched` (no reference run), `uncompared` (no metric in common), `pending`, then folded:
`small` (up to 0.2%) and `same`.

- The metrics that decide are the project's `summary_metrics`, else `main_metrics`, else `default_metric`, else all. A
  noisy runtime that a project lists among its main metrics only doesn't make every run a regression. The toolbar says
  which: "judged on 3 metrics".
- One regression is enough: a run whose PSNR improves and whose halos get worse needs a look.
- 0.2% is low on purpose, as small changes start folded: 1% of a 40 dB PSNR is 0.4 dB, a loss people want to see.
- Several references: the kinds are about the reference compared, like the Summary and the Diff.

## State
| What | Where |
|---|---|
| Order | `?sort_by=`: `attention` is the default when runs have reference runs, or some failed or miss their targets, and isn't written. Metrics sort worst first by default |
| Sections | `?group_by=`: `attention` (default with that order), `none`, `batch`, `configuration`, or `meta.<key>`, an input's metadata |
| Current run | `?run=<public id>`, replaced and not pushed: links open the page at that run |
| Layout | `?layout=`, else the browser's preference: `cards`, `sheet` (the former contact sheet), `tiles`, `rows` |
| Folded sections, the pane's width | the browser's preferences, per project where it makes sense |

**The order holds still.** It's computed when the results load. Runs that finish later update in place, and a button
applies the new order ("6 new results: reorder"). Filtering never reorders.

## Layouts
- **Cards** to judge, one run after the other. **Sheet** to compare images down the page: a strip per run, what it is
  and its metrics at the left, its images at the right, about 30% of the window high (`sheet_height`). It was the cards without the
  viewers' toolbars: less than a run per screen, with every plot and report. These now wait for a click.
- **Tiles** to find: a cover image, an edge colored by kind, a few metrics in the same order everywhere (`run_metrics`), the one that
  decided in bold. **Rows** for many runs or no images.
- **Said once.** What the section and the metrics' changes say already isn't written again (`Why`): only screen readers hear it.
  A run that didn't change has no verdict nor colored edge, only its values on a muted line: ink is for what needs a look.
- **The page never scrolls sideways.** A view is as wide as the page, whatever is in it (`ViewSectionBox`), and a card at most
  that wide: what's wider scrolls in its own box. Else one wide report pushes the buttons of the whole view out of the screen.
- Tiles, Rows and the metrics tables open the run in **the run pane**, docked on the right: the same card as in Cards,
  with every viewer. The list gets narrower and the run clicked stays at the same height under the pointer. We
  tried to reserve the pane's room from the start: half of the page stays empty for people who only look at the tiles.
- Tiles and Rows list the files of the runs on screen only, and get small images from the image server.
- Rows aren't the metrics tables: they don't compare values between runs. They have as many of the main metrics as fit.
- A layout chosen is the browser's preference. `?layout=` is for links to another one. Output files and By parameters
  have none.
- The View options stay where they are. The pane is on their left; when both don't fit, opening one closes the other.

## Covers
`webapp/src/layouts/cover.js`: the image that stands for a run in Tiles and Rows. The first image of the first visualization, as
at first, was often the input (the same whatever the code does) or a black frame.
- **One choice for the list, not one per run**: tiles are for scanning, so they show the same thing. The images are ordered once, for
  all the runs, and each run shows the first one it has.
- **`cover: true`** on a visualization decides. Without it: results before masks, inputs, ground truths, debug images and plots, by the
  names (`coverNames.js`), then images before videos, what most runs have, and the project's order.
- **An image that is the reference's in every run, while others change, is an input** whatever its name. Hashes say it, so we need
  files before the first cover shows: those of 6 runs, half of them changed, and of their reference runs (`useCoverFacts.js`), 2 s at
  most. It's decided once per batch: scrolling, sorting or filtering don't change the pictures. Nothing is listed for the many
  projects that declare one image.
- **Frames**: the middle one, the last one of what progresses (steps, epochs, stages), the first one of what is only numbered (cameras,
  images), and never one that compresses to much less than the others: it's blank. Cards show the last one: they have a slider.
- **No image**: a frame of the video, drawn by the browser, else the input's picture, paler and labeled, also behind the icon of runs
  that failed: people find the test they look for. Else its metrics.
- No picker on the page: hiding a visualization in the View options goes to the next image.

## Keyboard
`j` / `k`: next and previous run, in every layout and table; `Shift` + `j` / `k`: next and previous section. Arrows in
the grid, the rows and the tables. `Enter` opens the pane, `Esc` closes it. Never while people type, nor in dialogs,
nor when a viewer uses the key.

## Pull requests
1. The order, the sections and what's folded; Order and Group above the runs.
2. The run pane, from the metrics tables.
3. `j` / `k`, the position in the section's header, links to a run.
4. Sheet, Tiles and Rows.

## Left out
- **A rail**, a strip with a mark per run: the sections' headers stay in view and already say the kind, the count and
  the position. With the default order it would show one color per section.
- **Runs looked at**: what counts as "looked at" is a guess (scrolled past? open for a second?), and people would read it
  as "reviewed". Reviews are a decision people record: `docs/evals-and-reviews-plan.md`.
