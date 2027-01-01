---
name: release-notes
description: Write or update QA-Board's release notes (website/release-notes/YYYY-MM.md) for a user-visible change - whether one is needed, which file, how to edit the feature's bullet instead of adding one, the style, and the limits `release_notes.py check --strict` enforces in CI. Use when a change touches the web app, the `qa` CLI, qaboard.yaml or the server/admin side, when `release_notes.py check` fails, or when release notes conflict in a merge.
---

# Release notes

The file's format: the comments of `website/release-notes/_template.md`. Style and positioning: `website/STYLE.md`.
How maintainers publish a note: `website/CLAUDE.md`.

## Is a note needed?
Yes, in the same PR, for a user-visible change: the web app, the `qa` CLI or SDK, qaboard.yaml, the server and its
administration (install, configuration, migrations). No for refactors, CI-only, tests, dev tooling and typo changes.
Polish or fixes of something added in the same period aren't bullets either (readers never saw the old behavior).

## Which file
```bash
ls website/release-notes/          # YYYY-MM.md (month), YYYY-qN.md, YYYY.md (older, quieter periods)
grep -l '^draft: true' website/release-notes/*.md
```
- Write in the current month's note (`date -u +%Y-%m`), a draft or a published preview. Never add to a note whose
  period is over and that is published.
- The next months' drafts hold features that are built already and announced later, a few at a time. A change to one
  of those features edits its bullet there. What readers must act on (renames, changed defaults, upgrade steps,
  security fixes) always goes in `website/docs/upgrade-notes.mdx`, and what affects most
  people also in the current month's note, in a bullet under *Upgrading* that links to it.
- When a note is full, group its bullets, one per feature area, and drop the polish: don't open another month ahead.
- No file for the month yet (the month just changed): create it, then replace the generated commit list and TODOs
  with what your change adds (the frontmatter's TODOs are for maintainers to write at publication):
  ```bash
  uv run website/release-notes/release_notes.py draft YYYY-MM --write    # draft: true; fails if it exists
  uv run website/release-notes/release_notes.py changelog YYYY-MM        # the period's commits by area (raw material)
  ```
- Periods can't overlap (`check` fails). A PR that merges after the month ended: when you merge master, move your
  bullet to the month it ships in.
- Don't move others' bullets to another period to get under the limits: maintainers choose what is announced when.

## Update, don't append
Read the section first. If the feature already has a bullet in this note, edit that bullet (extend it, or reword it
to say what the feature now does). One bullet per feature, not per commit or PR (two or three for a big one).
`## Fixes` is only for what shipped before the period.

## Where and how to write
- Sections, each once, in this order: `## Web app`, `## CLI and project setup`, `## Server and administration`,
  `## Documentation`, `## Performance`, `## Fixes` (`check` fails on duplicates, warns on others and on the order).
- Split by audience: what people see → Web app; what integrators write (qaboard.yaml, `qa` flags, code) → CLI and
  project setup; what admins install, configure or migrate → Server and administration. One short bullet each.
- Past ~6 bullets a section is grouped under `###` themes named like the app's areas (*Image viewer*, *Automated
  tuning*), biggest first: put the bullet under its theme.
- Each bullet: one change, starts with a verb, says what the reader can now do, 1-3 sentences, details linked to the
  docs as `[text](/docs/page-id)` (`check` verifies the links exist). No implementation details (endpoints the web
  app calls, packages, every variable's name); keep what readers must act on (renames, upgrade steps, security
  caveats).
- **Public repository**: no internal hostnames, paths, emails, people's names, commit shas or ticket ids.
- Frontmatter (`description`, `highlights`) is curated by maintainers at publication: leave it unless asked.

## Limits (`release_notes.py`)
On notes being written (a draft, or a period not over), `check` warns and `check --strict` (CI's `python` job)
fails past:

| | Constant | Limit |
|---|---|---|
| bullets per note (top-level `- ` under `##`) | `MAX_BULLETS` | 40 |
| bullets per `###` theme, or per `##` section without themes | `MAX_THEME_BULLETS` | 6 |
| characters per bullet (links count for their text only) | `MAX_BULLET_CHARS` | 400 |

`check` also validates the frontmatter keys, the highlights (2-4, up to 8), the sections, `<!-- truncate -->`, the
docs links, that periods don't overlap, and the docs links in `skills/`. Over a limit: merge bullets on the same
feature, cut the polish, shorten and link the docs.

## Check
```bash
uv run website/release-notes/release_notes.py check --strict
```
If it fails on a note your change didn't touch, master is already over a limit: say so in the PR rather than
trimming others' bullets in an unrelated PR (unless asked).

Nothing else to generate: the web app and the website read the `.md` at build time.

## Merge conflicts
The notes conflict often: keep both sides' bullets, merge two bullets on the same feature into one, re-run
`check --strict`.
