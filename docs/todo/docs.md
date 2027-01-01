# To do: docs and screenshots

What each section means: [README.md](README.md). The shot list is `docs-media/shots.yaml`, how to capture is
`docs-media/README.md`.

## To fix

### Screenshots
- **A regression that was accepted**: none of the quality gate's shots (`cli/gate`, `ci/step-summary`, `ci/pr-comment`) shows one. [S, docs]
- **The gateway's latency curve is hard to see in the dark theme** (`commit/attempt-tag`): `examples/serving-latency/qa/plots.py` draws it
  in a dark gray. Change the color, and reseed. [S]
- **`commit/events`** is a stand-in, on a made-up mission (`docs-media/standins/make.py`). `examples/robotics-3d` writes events, but only
  its loop closures: a real shot needs missions with a collision, a planner's error or a timeout, and a reseed. [M]
- **`commit/transcript`** is a stand-in, on the demo's own conversations (`docs-media/standins/make.py`), without the run's card.
  `examples/agent-evals` now writes *transcript.json*, and the capture is written: it waits for a reseed of the snapshot (the Docs
  media workflow with `reseed`: over an hour for the five stories), and was never run. Then delete the stand-in. [M]
- **Clips are 1x**: the CDP screencast of headless Chromium sends frames at CSS size (1440x900), not at the device
  scale (2x), so clips are softer than stills, most visibly the landing tiles (crops of 585-720 px). `meta.json`'s
  `scale` is now the frames' (`lib/record.ts`), so crops are right either way. Getting 2x frames (headed Chromium, or a
  device metrics override for the screencast) would need the clip budgets checked again.

### Docs
- **Release notes**: the drafts run to 2027-09, for features that are on master and mostly released already. The site and
  the landing page show the newest published note, so readers don't see them: publish them, or merge them in fewer notes.

- **Pictures of pages that have none**: the admin's [usage analytics](../../website/docs/backend-admin/usage-analytics.mdx), server actions,
  notifications, branding and monitoring, and the user guide's local changes. The demo has no data for most of them: a shot that sets
  its state first, like `admin/audit-log`. [M]
- **`activity/person`, `storage/quotas`, `project-admin/audit-log`, `admin/audit-log`** are stand-ins, made by their specs on a
  development server with the demo's database. Run the Docs media workflow on them, then delete the stand-ins. [S]
- **The HTTP API's reference says little of some endpoints**: `openapi.yaml` has no description for many parameters and answers. [M]
- **`tsc` fails in `docs-media/shots/`**: `commit.spec.ts` uses the view `artifacts`, that `View` in `lib/demo.ts` doesn't have. No CI job
  runs it. [S, no change]

## To decide

### Docs
- **Live viewers on servers' own docs**: only the public site has them, servers show pictures. The web app could serve its playgrounds, about
  a hundred more files in its image. [S, behaviour]
- **Should the docs of a release be built in strict mode?** `QABOARD_MEDIA_STRICT=1` fails on shots that aren't published yet, but no
  workflow sets it, not even for release tags: a release's docs show placeholders and stand-ins, with a warning. Today it would fail on
  the shots that pages show and that aren't captured (see the stand-ins above). [S]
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
