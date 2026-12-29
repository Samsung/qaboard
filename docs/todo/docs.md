# To do: docs and screenshots

What each section means: [README.md](README.md). The shot list is `docs-media/shots.yaml`, how to capture is
`docs-media/README.md`.

## To fix

### Screenshots
- **The quality gate's**, from before its new comment and settings page: `cli/gate`, `ci/step-summary`, `ci/pr-comment`, `project-admin/gate`. None shows a
  regression that was accepted. [S, docs]
- **`commit/recording`** is a stand-in (`docs-media/standins/make.py`): a capture on the demo needs a real device scale factor
  of 2 (a headful browser with `--force-device-scale-factor=2`), and the demo's snapshot recomputed so its runs have
  *recording.mcap*.
- **The other stand-ins**, `commit/attempt-tag` and `logs/attempts`, wait for a story with reruns (seed.py has none).
  See their `needs:` in `shots.yaml`.
- **A shot of the transcript viewer** (`commit/transcript`), for `user-guide/other-viewers#transcripts`,
  `docs/viewers#transcripts` and the agent use case: needs `examples/agent-evals` to write *transcript.json*
  (`docs/evals-and-reviews-plan.md`, step 1) and a reseed of the snapshot (the Docs media workflow with
  `reseed`: over an hour for the five stories). Until then the playground shows it: `/transcript-viewer.html`.
- **Clips are 1x**: the CDP screencast of headless Chromium sends frames at CSS size (1440x900), not at the device
  scale (2x), so clips are softer than stills, most visibly the landing tiles (crops of 585-720 px). `meta.json`'s
  `scale` is now the frames' (`lib/record.ts`), so crops are right either way. Getting 2x frames (headed Chromium, or a
  device metrics override for the screencast) would need the clip budgets checked again.

### Docs
- **Release notes**: November's note was published as a preview with 1.2.0 (November 14) and got bullets since: at the
  start of December, curate it again (`description`, `highlights`, `date`: "Publishing" in `website/CLAUDE.md`).

## To decide

### Docs
- **Should the docs of a release be built in strict mode?** `QABOARD_MEDIA_STRICT=1` fails on shots that aren't published yet, but no
  workflow sets it, not even for release tags: a release's docs show placeholders and stand-ins, with a warning. Today it would fail on
  5 shots that pages show: `commit/results-picker`, `commit/add-reference`, `commit/events`, `commit/recording` and
  `logs/attempts`. Capture them first (the last two wait: see above). [S]
- **`slides/flame-graphs.jpg`** (blog, June 2020) is the last screenshot from before the overhaul. It shows a
  person's name, an internal branch and project, and class names of internal code, public since 2020: replace it with
  a shot of the demo, or keep it as the post's picture of its time.

### The project, as outsiders see it
- **Code of conduct**: ours is adapted from version 1.4 of the Contributor Covenant, shortened. The standard text (2.1) is what
  GitHub recognizes and people expect, and says how reports are handled. Who receives them? [S, docs]
- **Automatic updates and scans**: no Dependabot or Renovate, no CodeQL. Actions are pinned by commit, so nobody hears of
  their fixes. Start with security updates and a weekly grouped pull request for the actions. [S]
- **GitHub's settings** (not in the repository): private vulnerability reports, Discussions, topics, a description that says
  what the README says. [S]
- **`docs/docs-overhaul-plan.md`** is a plan from October 2026 that says its first phase is in progress. If it's over: delete it, and keep what's
  left here. [S, docs]
- **`.github/workflows/pypy.yml`** publishes to PyPI: `pypi.yml` would say so, but PyPI's trusted publisher names the file, so
  both change together. [S]

## Waiting

### Screenshots
- The Quality page (**Admin → Quality**) has a table of metrics, with stars and tolerances, since June 2027: retake its
  screenshots once the version is released, on the demo server. [S, docs]

### Website
- **Docusaurus 4** (canary only in November 2026). `future.v4` flags not on yet: `siteStorageNamespacing` (readers lose
  their saved theme and tabs once), `useCssCascadeLayers` (check the pages visually). `markdown.mdx1Compat.comments`
  is still on for the `<!-- truncate -->` and other HTML comments of the release notes and blog posts: moving them to
  `{/* truncate */}` means changing `release_notes.py` (writes and checks them) and `webapp/releaseNotes.js` (renders
  the notes with markdown-it after removing `<!-- -->`: `{/* */}` would show as text).
- DocSearch 4.5's Ask AI suggested questions, if we turn Ask AI on in Algolia.

## Known limits

### Docs
- **Detection-eval numbers**: int8 results differ a little between GitHub's runners and other machines, even with the
  reference QDQ arithmetic (e.g. indoor minmax 0.0713 vs 0.0647). Quote only numbers from the published demo data.
  The story's `int8-tuned` commit uses `quant_keep_fp32: first-conv`, while the CI's `qa optimize` ranks
  `quant_keep_fp32: none` best: say "the team picked" rather than "`qa optimize` found" if a page shows the commit.

### Website
- **The docs site's build hangs silently** (`yarn build`, idle after the media plugin's "remote mode" line, no child
  process, no socket) with a `.docusaurus` cache from an earlier build of other docs; `rm -rf website/.docusaurus`
  fixed it (December 2026). Not reproduced on purpose; CI builds from a clean checkout. [S, behaviour]
- The website deploy workflow only runs on master pushes that touch what the site builds from (`paths:` in
  `website.yml`: `website/`, the chart, examples, the shots...).
