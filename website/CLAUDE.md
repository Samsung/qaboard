# website/CLAUDE.md
The Docusaurus docs site and the release notes. Writing style, page structure, screenshots, positioning: `STYLE.md`.
The site is public: no internal hostnames, paths, emails or people in `docs/` (root `CLAUDE.md`).

## Commands and deploy
```bash
yarn install && yarn start         # dev server
QABOARD_MEDIA=remote yarn build    # static site, fails on broken links and MDX errors
uv run release-notes/release_notes.py check --strict   # notes' frontmatter, docs links, length
```
- Build once when you add or move links, anchors or pages: a broken one fails several CI jobs (the Docker images build the site
  too). `QABOARD_MEDIA=remote` is for machines without access to the media host.
- `docs/reference/` is generated from the schemas, openapi.yaml and `qa`'s code: edit their descriptions, not the pages. Guides link
  to it rather than list every key. Live viewers (`<Playground>`) and how the reference is made: `README.md`.
- When you move or remove a page, add a redirect in `docusaurus.config.ts`.
- `.github/workflows/website.yml` deploys `master` to GitHub Pages, then has Algolia crawl it for the search. The crawler skips
  elements marked `data-nosearch`; its config lives in the Algolia dashboard (`README.md`).

## Docs structure
- `docs/` has one sidebar per audience (`sidebars.ts`), and **Reference** for exact names: **User guide** (`docs/user-guide/`, people looking at
  results in the web app), **Project integration** (wrapping code with `qa`, qaboard.yaml, runners, integrations),
  **Admin** (`docs/backend-admin/`, running the server).
- A change to how people use the web app updates its user-guide page: one page per task; the viewers have their own
  (`user-guide/image-viewer`, `video-viewer`, `other-viewers`; their formats for integrators in `docs/viewers`).
- A page with sub-pages becomes a sidebar category whose `link` is that page (no file moves, URLs stay). Sidebar
  labels come from the pages' front matter `sidebar_label`: a `label` in `sidebars.ts` is ignored for docs.
- Entry points by audience: `docs/get-started/overview.mdx` and the homepage (`src/pages/`) both have a "Where to start":
  update both when a new audience-level entry point appears.
- Pages for one site's users live in that site's repository, never here (`site-docs/` in its site directory, built only into
  that site's web app with `QABOARD_SITE`; example: `deployments/example/site-docs/`).

## Release notes
Shown in the web app's "What's new" panel (pops up once when a period with notes is over) and on the site at
`/release-notes`. Which file, sections, limits, conflicts: skill `release-notes`. Format: `release-notes/_template.md`.
- **Update, don't append**: one bullet per feature, not per commit or PR (two or three for a big one). Polish and fixes of
  something added in the same period aren't bullets, not even under Fixes: `## Fixes` is for what shipped before the period.
- **Split by audience, not by commit**: a change for several audiences gets one short bullet each, saying only what that
  audience does.
- **Write for the reader**: one change per bullet, starting with a verb, what they can now do, 1-3 sentences, details
  linked as `[text](/docs/page-id)`. No implementation details (endpoints the web app calls, packages the image
  installs, every variable's name); keep what readers must act on (renames, upgrade steps, security caveats).
- **Publishing** (maintainers, start of the next month or for a big release): curate; write `description` (1-2
  sentences) and 2-4 `highlights` (up to 8 for a big release: title, `audience`: users | project-integration |
  admins, a Blueprint `icon` name, plain-text `description` with backticks for code, optional `link: /docs/...`); set
  `date` to the publication date; remove `draft: true`. A published note whose period isn't over is a preview
  ("In progress"): keep adding bullets. It pops up once, after the period's last day (not when the period ended over
  60 days ago). "Seen" is per period: later edits don't notify again.
