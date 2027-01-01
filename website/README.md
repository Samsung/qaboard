# QA-Board's website and docs
The [website](https://samsung.github.io/qaboard), the docs and the release notes, built with
[Docusaurus](https://docusaurus.io/). The rules to follow when you write are in [CLAUDE.md](CLAUDE.md) and
[STYLE.md](STYLE.md).

### Start it
```bash
yarn install
yarn start     # http://localhost:3000/qaboard/: most changes show without a restart
yarn build     # what CI runs: it finds broken links
```
The docs are also built into the web app, at */docs*: `QABOARD_DOCS_FOR_WEBAPP=1 yarn start` serves them there.

With Docker (add your site's overlay if you have one, e.g. `-f ../qaboard-site/mysite/mysite.yml`), on
http://localhost:6051/docs:
```bash
docker compose -f docker-compose.yml -f development.yml up website
```

### Site docs
A site's folder in its site directory (website/docs/backend-admin/site-directory.mdx) can have `site-docs/`: pages for
its users (e.g. how to install its site package). They are only built into that site's web app: set
`QABOARD_SITE=<site>` (e.g. in its env file, it's a build arg of the `website` image, which gets the folder as its
`site-config` build context). `docusaurus.config.ts` reads `$QABOARD_SITE_DIR/<site>/site-docs/` (relative to the
repository, default `deployments/`), else `site-docs/<site>/` here. They get their own navbar item (the `label` in
`_site.json`), and `<SiteInstructions />` links to them from the public pages. To preview them:
```bash
QABOARD_SITE=example yarn start                                        # deployments/example/site-docs/
QABOARD_SITE=mysite QABOARD_SITE_DIR=../qaboard-site yarn start        # your site's
```

### Screenshots and clips
Pages show the web app with `<Shot id="commit/image-sbs" />`, `<Clip id="commit/image-diff" />` and
`<Compare before="..." after="..." />`, no import needed. The ids come from `docs-media/shots.yaml`, the published files
from `media.json` (see `docs-media/README.md` and `STYLE.md`). A shot that isn't published yet shows as a placeholder.

- `yarn start` loads the media from the bucket's public URL (`base_url` in `media.json`).
- `yarn build` downloads the media the pages use into `.media-cache/`, and serves them with the site.
- `QABOARD_MEDIA=placeholder yarn build` needs no network access; `QABOARD_MEDIA_BASE_URL=<mirror>` downloads from a
  mirror instead.
- `QABOARD_MEDIA_STRICT=1 yarn build` fails on shots that aren't published yet and on unused ones.

The build fails on unknown shot ids.

### Stack tabs and repository files
- `<StackPicker />` sets every stack-dependent tab group at once (`<Tabs groupId="server" queryString>`): the
  groups and values are in `src/components/stack.ts`, and the build checks the tabs against it (`plugins/stack`).
  See `STYLE.md`.
- `<RepoFile path="charts/qaboard/kind.yaml" />` shows a file of the repository in a code block. It's imported at
  build time (`plugins/snippets`), so the docs show the file as it is. CI configurations no CI of ours runs live in
  `snippets/` and are shown with `untested`.
- The website's docker image is built from the repository's root, and only gets the files listed in
  `Dockerfile.dockerignore`: add a file there before showing it.

### Live viewers
`<Playground id="flame-graphs" />` shows a viewer that runs in the page, on samples or on the reader's files, which stay in
their browser. The list is `src/components/Playground/playgrounds.json`; the pages are the web app's own playgrounds, built
on their own:
```bash
cd ../webapp && npm ci && npm run build:playground     # build-playground/, that the website's build picks up
```
Without that folder, and in the docs built into the web app, the component shows its children instead: give it the
`<Shot>` or `<Clip>` of the same viewer. `QABOARD_PLAYGROUND=required` (set in CI) fails the build when the folder is missing.
To add one: a `playground.jsx` in the viewer's folder, its page in `webapp/vite.playground.config.js`, and its entry in the JSON.

### Generated reference
`docs/reference/` is made from what the code reads, at build time (`plugins/reference`), so there is nothing to keep in sync:
- `<SchemaReference>`: qaboard.yaml, batches and metrics, from `qaboard/schemas/`. To explain a key better, edit its `description` there.
- `<ApiReference>`: the HTTP API, from `backend/backend/openapi.yaml`. A new tag needs its page, the build says so.
- `<CliReference>`: `qa`, from `reference/qa-cli.json`, which is committed, because the website is built without Python:
  `uv run tests/scripts/cli_reference.py` after a change to a command or an option (`tests/test_cli_reference.py` checks it).

### Deployment

The Website workflow (`.github/workflows/website.yml`) deploys `master` to GitHub Pages (repository Settings > Pages >
Source: GitHub Actions). The Algolia crawler updates the search index every day; to update it right after a deploy,
the workflow also starts a crawl when these repository secrets are set, from the Algolia dashboard's Crawler pages:
- `ALGOLIA_CRAWLER_ID`: the id in the crawler's URL, `crawler.algolia.com/admin/crawlers/<id>/...`
- `ALGOLIA_CRAWLER_USER_ID` and `ALGOLIA_CRAWLER_API_KEY`: Crawler > Settings (the key shows only right after you
  regenerate it, and regenerating it breaks whatever uses the old one)

The crawler's configuration lives in the Algolia dashboard. To group the results by docs section (Get started, User
guide, Project integration, Admin) and leave out what's the same on every page, its `recordExtractor` starts with:

```js
recordExtractor: ({ $, helpers }) => {
  // Headings' "#" links, tab labels, and what the docs mark data-nosearch (e.g. <RepoFile>'s footer)
  $('.hash-link, [role="tab"], [data-nosearch]').remove();
  // The docs section (src/components/DocsSwitcher), else the active navbar item ("Release notes", "Blog")
  const lvl0 =
    $('nav[aria-label="Docs sections"] a[aria-current]').attr('data-section') ||
    $('.navbar__item.navbar__link--active').last().text() ||
    'Documentation';
  return helpers.docsearch({
    recordProps: {
      lvl0: { selectors: '', defaultValue: lvl0 },
      // ...the rest as in DocSearch's Docusaurus template
```

### Search engines and AI assistants
Google says its AI Overviews and AI Mode need nothing more than pages it can index
([AI features and your website](https://developers.google.com/search/docs/appearance/ai-features)). The public site's
build gives search engines and AI assistants what they read (the docs built into the web app get none of it, and are
`noindex`):
- `trailingSlash: true`: GitHub Pages redirects `/docs/page` to `/docs/page/`, so links, canonical URLs, the sitemap and
  the structured data use the URL that's served.
- `sitemap.xml` lists the pages, without tags, archives and pagination, with each page's last commit as `<lastmod>`
  (the workflow checks out the whole history for it). Docs pages show the same date as "Last updated".
- The landing page describes QA-Board in schema.org JSON-LD (`SoftwareApplication`, in `src/pages/index.tsx`). Docs
  pages carry breadcrumbs, release notes a `BlogPosting` (Docusaurus's, with the trailing slash added by
  `src/components/structuredData.ts`). Only facts the pages show: no ratings, no prices.
- `llms.txt` ([llmstxt.org](https://llmstxt.org)) lists every docs page by audience with its `description`, for coding
  agents, and links to each page as Markdown: its address with `.md` instead of the last `/` (`plugins/llms-txt`, from the
  built HTML). **Copy page** at the top of pages copies the same. Pages' `description` is also what search results show: one sentence on what the reader
  can do, under about 160 characters (results cut the rest).
- The landing page's tabs keep every tab's text in the HTML, `hidden` until picked: crawlers don't click.

To see how Google indexes the site and what people search to find it, add a **URL prefix** property for
`https://samsung.github.io/qaboard/` in [Search Console](https://search.google.com/search-console) and choose the
**HTML tag** method. The maintainers' token is the default in `docusaurus.config.ts`; another one goes in the repository
variable `QABOARD_GOOGLE_SITE_VERIFICATION` (Settings > Secrets and variables > Actions > Variables). Run the Website
workflow on `master`, click **Verify**, and submit `sitemap.xml`. [Bing Webmaster Tools](https://www.bing.com/webmasters) (Bing's index also serves Microsoft
Copilot) can import the property from Search Console, or verify with its own tag in
`QABOARD_BING_SITE_VERIFICATION`. Keep the tags: the property stays verified only while the tag is there. Without a
token, the build adds no tag.
