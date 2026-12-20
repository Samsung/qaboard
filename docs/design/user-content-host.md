# A host for users' files
Status: phase 1 done (December 2026: the file page, `QABOARD_FRAME_HTML`); phase 2 done (December 2026:
`QABOARD_FILES_URL`, off by default), a host per project with a cookie of its own: see [§5.7](#57-as-built-december-2026).
Code of phase 1: `services/nginx/conf.d/qaboard-files.conf`, `snippets/qaboard-files.conf`, `backend/backend/api/files.py`
(`frames_file`), `webapp/src/files/UserFile.jsx`, `backend/backend/security_review.py` (`files_host`). Phase 2:
`backend/backend/files_host.py` (labels, tokens, cookies), `api/files.py` (`open_file`, `files_host_sign_in`, `authorize_on_files_host`),
`services/nginx/files-host.sh`, `conf.d/qaboard-files-host.conf`, `snippets/qaboard-files-host.conf`, the chart's
`ingress.filesHost`; tests in `tests/test_nginx_files.py` (real nginx) and `backend/tests/test_files.py`. Docs:
`website/docs/backend-admin/security.mdx` ("Users' files"), `deployment.mdx` ("Hosts for users' files"),
`website/docs/user-guide/files.mdx`. Left: `docs/warts.md` (Security).

## 1. The problem
People send runs' outputs, reports and artifacts to QA-Board, and QA-Board serves them back from its own host, under
`/s/`. On a server where anyone can sign up and make a project public, anyone can upload an HTML page (a fake sign-in
page, a download lure) and send its link: it opens on QA-Board's host name, the one people trust and bookmark. Besides
fooling people, it gets the server reported: Google Safe Browsing and similar lists flag a **whole registrable domain**
(`example.com`, not one path) once it serves phishing, and browsers then show a red page in front of everything there,
the web app included, until the admins request a review.

Scripts were the first worry and are handled: since November 2026 users' HTML, SVG and XML files get a
`Content-Security-Policy: sandbox` (`QABOARD_SANDBOX_HTML`): they run without QA-Board's origin, so they can't read the
session or call the API as the person looking. But a sandboxed page still *looks* like anything its author wants, on
QA-Board's address. The fix that works is the one large hosts converged on: users' files are never a page of the
product's host.

## 2. What others do
- **GitHub.** Users' content is served from other registrable domains: `raw.githubusercontent.com` (files of
  repositories), `objects.githubusercontent.com`, `user-images.githubusercontent.com`, `gist.githubusercontent.com`,
  and Pages on `<user>.github.io` (moved off `github.com` in 2013 for this reason). `github.io` is in the **Public
  Suffix List** (PSL), so each `<user>.github.io` is a separate site to browsers: it can't set cookies for the others,
  and blocklists can flag one user's site without flagging the rest. `raw.githubusercontent.com` serves everything but
  images as `text/plain; charset=utf-8` with `X-Content-Type-Options: nosniff` and
  `Content-Security-Policy: default-src 'none'; style-src 'unsafe-inline'; sandbox`: a raw HTML file shows as text,
  never as a page. Private repositories' raw files take a short-lived `?token=` in the URL instead of the github.com
  session (the user's cookies never reach that host). Pages sites have limits (1 GB per site, a soft 100 GB/month of
  bandwidth), and an abuse report form with takedowns.
- **Google.** Users' content (Drive previews, Sites, attachments, Colab outputs, photos) is served from
  `*.googleusercontent.com`, with a random subdomain per document or per user, URLs signed and short-lived for private
  content. Colab outputs and Apps Script web apps run users' HTML in a frame on such a subdomain; Apps Script shows a
  bar above it saying another user, not Google, made it.
- **Others.** GitLab Pages (`*.gitlab.io`, in the PSL); Dropbox's `dl.dropboxusercontent.com`; Slack's files with
  signed URLs. Common traits:
  1. **Another registrable domain**, not a subdomain of the product's: a subdomain shares the product's reputation on
     blocklists and can set cookies on the parent domain.
  2. **One origin per tenant** where tenants' pages run scripts (subdomains + the PSL), so they can't read each other.
  3. **Raw files as text** (`text/plain` + `nosniff` + a `sandbox` CSP) unless the product means to host pages.
  4. **No session of the product** on that domain: private files need a capability in the URL, short-lived, scoped.
  5. **A way to report abuse**, and takedowns that don't need an engineer; **limits** on size and bandwidth.

## 3. Where QA-Board renders users' files as documents (audit, December 2026)
"Top level" is what a link opened in a tab does, the case that matters for phishing and blocklists.

| Path | What | Content-Type | Headers | Top-level navigation |
|---|---|---|---|---|
| `/s/<path>` (nginx `alias`) | runs' outputs, uploads (`QABOARD_UPLOAD_ROOT`), commits' artifacts, exports (`0.qa.html` redirects, `.url` files) | nginx `mime.types`, else `application/octet-stream` | `nosniff`; active types (HTML, SVG, XML, XSL...): CSP `sandbox` (with `allow-scripts allow-forms` only in frames); `Vary: Sec-Fetch-Dest` | **HTML, SVG, XML: the file page** (phase 1) with `QABOARD_FRAME_HTML`; PDFs and images render on the host; `?download`: attachment |
| `/s/<path>` of runs in a bucket (`/__qaboard/object`, nginx proxy) | the same, in a project's S3 bucket | Python `mimetypes` (the backend), so `.xsl`, `.xht`... too | the same CSP and `nosniff` | active types: the file page (the backend's `X-Accel-Redirect`); big other files: a 302 to the bucket's own signed URL (PDFs render there, on the bucket's domain) |
| `/s/...` on 401/403 | QA-Board's sign-in page for files (`files.html`) | `text/html` | app headers | QA-Board's own page |
| `/api/v1/inputs/<id>/file` | input images | only `BROWSER_IMAGES` (JPEG, PNG, GIF, WebP, BMP, AVIF; no SVG) | `nosniff` | an image |
| thumbnails, inputs' previews | images | re-encoded by the server | | an image |
| `/iiif/` (Cantaloupe) | tiles of images | raster formats only | | an image (its error pages: not checked) |
| the web app's viewers | text, JSON, CSV, logs, metrics... | fetched as data | | rendered by React as text; HTML outputs in a `srcdoc` frame without QA-Board's origin (`HtmlFrame.jsx`) |
| `build/mcp-app.html` | the app of `qa mcp` | QA-Board's own build | | renders results as text |
| backend HTML | the OAuth error page (escaped), the OpenAPI docs page | `text/html` | | QA-Board's pages, no user HTML |

Other ways users' words pass as QA-Board's (not files, not changed here):
- **Emails from QA-Board's sender**: the sign-up verification email says "Hi {full name}" with a name and user name the
  stranger chose, to any address they type (captcha and per-address limits slow it); password resets include the
  user name; batch emails carry the batch label and project name in their subject (to who started the batch);
  access requests to admins carry the requester's text. A follow-up: drop the free-text name from the verification
  email, and cap and quote user-chosen strings in subjects.
- **Explore and the welcome page** show public projects' names, descriptions (plain text) and avatars to visitors
  who aren't signed in: a project named like an official notice reads as QA-Board's.
- Commit messages, branch names, and the link buttons of integrations in `qaboard.yaml` (to any URL) on public projects.
- Other sites can frame `/s/` files (no `frame-ancestors` on them; the app's pages have one): the frame shows the
  user's file under the other site's address bar. A follow-up once phase 2 ships (people embed reports in wikis).

## 4. Phase 1 (done): the file page
Without a second host, a user's HTML, SVG or XML file opened in a tab is never the page: nginx answers QA-Board's
file page instead (`/__qaboard/files.html`), at the file's URL, which shows a banner:

> A file uploaded to **project** by **who**, hosted by QA-Board. QA-Board didn't write it: don't type passwords or
> personal details in it. [Report] [Download] [Results] [Folder]

and the file under it, in a frame without QA-Board's origin (scripts run, forms can't be sent; SVG as an image, XML as
text). "Report" is `web.support_url` when admins set it (a mailto gets a subject and the file's URL).

- **How it tells a tab from the rest**: `Sec-Fetch-Dest: document` (a navigation of the top-level page). Frames
  (`iframe`), `fetch` (the viewers, `empty`), images, and clients without `Sec-Fetch-*` headers (`qa`, scripts, curl,
  old browsers) get the file as before; `?download` gets it as an attachment. `Vary: Sec-Fetch-Dest` keeps the two
  apart in caches. The page fetches the file itself (`fetch` → the file), then renders it with `srcdoc`.
- `Sec-Fetch-Dest` comes from the browser, not the page's author: a phisher can't make a victim's browser drop it.
  Browsers without it (Chrome < 80, Firefox < 90, Safari < 16.4) get the file sandboxed, as before.
- **Default**: on, whenever `QABOARD_SANDBOX_HTML` is (also on by default): it only changes what a tab shows, and it
  gives scripts back to reports opened in a tab (with the sandbox alone, they ran without scripts). Off with
  `QABOARD_FRAME_HTML=false`.
- **Residuals**: PDFs and raster images still render on the host (browsers don't show PDFs in sandboxed frames); a
  crawler without `Sec-Fetch-*` headers sees the raw file (sandboxed); the file page itself is on QA-Board's host, so a
  scanner that reads the frame's content may still attribute it to the host. Phase 2 removes these.
- Exports' `0.qa.html` redirect to the web app inside the frame: the app sees it has no origin (`window.origin ===
  'null'` in a frame) and shows a link that opens the page in a tab instead.
- The security review (Admin → Security) lists "A host for users' files" (`QABOARD_FILES_URL`): not needed when sign-ups
  are closed and sending results needs a token, else a recommendation, "not available yet".

## 5. Phase 2: `QABOARD_FILES_URL`
A second host name that serves users' files, and nothing else. Off by default: unset, nothing changes.

### 5.1 The host
- **Another registrable domain** than the app's: `https://qaboard-files.example.net` for `https://qaboard.example.com`,
  not `files.qaboard.example.com` (shared blocklist reputation, shared cookies). The security review warns when
  `QABOARD_FILES_URL`'s registrable domain is the app's (computed with the PSL, as `tldextract` does; an approximation
  on the last two labels for intranet names).
- Per-project subdomains (`<project-hash>.qaboard-files.example.net`) and a PSL entry are **not** required: files run
  sandboxed (opaque origin: no storage, cookies or service workers), so they can't read each other through their
  origin. They would only help blocklists flag one project rather than the files host: an option for large public
  servers, later (wildcard DNS and certificate, a PSL request that takes weeks).
- The files host has no session, no API, no web app: nginx answers `/t/<token>/s/<path>` (and the bucket proxy) and
  404s the rest; it drops `Cookie` and `Authorization`, adds `X-Robots-Tag: noindex`, `nosniff` and the `sandbox` CSP
  on active types (defence in depth). No `frame-ancestors`: pages opened in a tab or framed elsewhere are fine there,
  that's the point of the host.

### 5.2 Signing in: capabilities in the path
The files host can't see the app's session cookie (another site), and must not: a cookie there would let any file's
script read every file the person can. Instead, like GitHub's raw tokens and Google's signed URLs:
- The web app asks for a URL (`POST /api/v1/files/access {path}` → `{url, expires_at}`), or gets it with the run
  (`describe_run`). The token is **in the path**, `https://files.../t/<token>/s/<run's folder>/report.html`, so the
  report's relative links (its images, scripts, CSS, other pages) keep it.
- **Scoped** to one folder: a run's output folder, an export, a commit's artifacts (the folder `files.authorize_files`
  checked). **Read only**, `GET`/`HEAD`.
- **Stateless and short-lived**: `v1.<expires>.<user>.<folder hash>.<HMAC-SHA256(secret)>`, 15 minutes to open (the
  page then loads within that time; reloading the file page mints a new one). Not a database row as images tokens are
  (`tokens.mint_for_images`): there would be one per file people open. Each request still checks that the user can
  read the folder (`files.authorize_files`, cached a few seconds), so removing someone's access works at once.
- **Public projects' files** need no token: `/s/<path>` on the files host works for what anonymous visitors can read.
- **Refused on the app host**, as images tokens are refused everywhere but the image server: `actor.resolve_actor`
  rejects `/t/` tokens, and `files-auth` accepts them only with the files host's `Host`.
- The secret: `QABOARD_FILES_SECRET` or derived from the app's secret key (HKDF with a label), rotated with it.

### 5.3 The app host
- `/s/<path>` requested as a document, a frame, an object or an embed (`Sec-Fetch-Dest`), for **all** types (PDFs
  too): a 302 to the files host (a token in it for private files), or the file page when people want the banner
  (QABOARD_FRAME_HTML: the page frames the files host's URL with `src=` instead of `srcdoc`).
- `fetch` (`Sec-Fetch-Dest: empty`), images, and requests with a token (`qa`, scripts): served on the app host, as
  today. So the web app's viewers, which fetch data from `output_dir_url` (35 files), don't change, and `qa` doesn't
  either (it prints app URLs and reads with its token).
- Requests without `Sec-Fetch-*` and without a token, for active types and PDFs (old browsers, crawlers): the 302 too.
- `HtmlFrame` (HTML outputs in run cards) frames the files host's URL when there is one, else `srcdoc` as today.

### 5.4 Deployments
- `configure.sh` writes a `server` block for `QABOARD_FILES_URL`'s host name (`snippets/qaboard-files-host.conf`),
  next to the app's; it needs its own TLS certificate. Compose: one more env var and the certificate; the chart: a
  second host in the ingress (`ingress.filesHost`), the proxy's env. The site overlays include the new snippet when
  they opt in.
- Admins buy or pick another domain; on an intranet a second name in another internal zone is enough (blocklists
  matter less there, cookies' isolation still does).

### 5.5 Abuse, takedown, limits
- **Report**: the banner's link (`web.support_url`); the security review asks for it on open servers.
- **Takedown**: admins already delete runs and projects (audited). Add an admin action that blocks a path at once
  (an nginx map from a file the backend writes, or a check in `files-auth`), before the slower deletion and for
  bucket objects.
- **Limits**: storage quotas exist (`docs/design/storage-quotas.md`); bandwidth per project isn't measured. Admins of
  open servers should set quotas for new projects and people (Admin → Overview lists what isn't).

### 5.6 Size
About **1.5 to 2 weeks** for one person (size L), tests and docs included:

| Part | Days |
|---|---|
| Backend: signed folder tokens, the access endpoint, `files-auth` on the files host, refusals on the app host, the security review, tests | 3 |
| nginx: the files host's server block, the app host's redirects, `configure.sh`, `test_nginx_snippets.py`, the overlays | 2-3 |
| Web app: the file page and `HtmlFrame` frame the files host; `config.files_url` | 2 |
| Compose and Helm (second host, TLS), the quickstart and Helm e2e with two host names | 1-2 |
| Docs (security, start-server, the user guide), release notes | 1 |

### 5.7 As built (December 2026)
What differs from the plan above:
- **A host per project, a cookie per host, no token in the address bar, no links that expire.** The first version had
  one files host and tokens in the path (`/t/<token>/s/...`), refreshed through the app. It had a hole: the app's
  session cookie is `SameSite=Lax`, sent with top-level navigations, so a page on the files host could
  `window.open('/s/<another project>/x.html')` on the app's host, which signed the victim in and sent the window back
  to the files host, the page's own origin, where it read the other project's file. Folder-scoped tokens didn't help:
  the token was minted for whatever was asked. Now `QABOARD_FILES_URL` is a base: a project's files are at
  `https://<label>.<base>/s/<path>`, and the app sends each file to its own project's host, never to the asking page's.
  - The label: a keyed hash (`QABOARD_FILES_SECRET`, else derived from the secret key) of what decides who reads the
    file (`files_host.scope_of`): its project, or the projects of a folder sub-projects share, a
    `QABOARD_LOGIN_RESTRICTED_YAML` folder, a Unix permissions root, or nothing (one host for files of no project).
    Of the file and of its symlinks' target. It doesn't change with the project's name nor say its id
    (`projects.hide_integer_ids`). nginx passes the host's label, the backend checks it's the file's.
  - Signing in: without the host's cookie, a private file redirects to its app URL (`/s/<path>`, the stable one), which
    checks the session and redirects to `<host>/_auth?token=<a minute, this user and host>&next=/s/<path>`. The files
    host sets `__Host-qaboard-files` (`Secure`, `HttpOnly`, `SameSite=Lax`, `Path=/`, a week but never past the app
    session; signed user id + app session id + host + expiry) and redirects to `/s/<path>`. The cookie is renewed when
    past half its life (nginx passes the check's `Set-Cookie` on), so pages left open keep loading. Each request checks
    that its app session (`user_sessions`) is still active, so signing out of QA-Board ends it, and `authorize_files`
    for its user. What's read with it is `Cache-Control: private, no-cache` (public files: `no-cache`).
  - Pages on a project's host run as they are (no CSP sandbox): their origin is their project's, and only the person's
    access to that project is at stake. `Cross-Origin-Resource-Policy: same-origin` keeps other projects' pages from
    loading its scripts (sibling hosts are the same site: the cookie is sent).
  - Only top-level navigations go to the files hosts: in the app's frames (cross-site), a `SameSite=Lax` cookie is
    neither set nor sent, and third-party cookies are going away. Frames stay sandboxed on the app's host (phase 1).
- **One server block, all the names.** No `server` block of its own: the files hosts are answered by the app's server,
  whose `/s/` locations (one per storage folder in sites' configurations) stay the only ones. `files-host.sh` (run by
  `configure.sh`) writes which `$host`s are files hosts and their label; `conf.d/qaboard-files-host.conf` maps what
  each host does, and `snippets/qaboard-files-host.conf` (included by `qaboard-files-server.conf`, so every site gets
  it) refuses everything but `/s/` and `/_auth` there. DNS and TLS: a wildcard record and certificate.
- **No access endpoint for the web app, no `HtmlFrame` change.** The app's host answers navigations with a 302 from
  `GET /api/v1/files/open` (nginx asks it, `@qaboard_files_host_open`). Run cards' HTML outputs keep `srcdoc`.
- With a cookie, refusals are answered like missing files: never back to the app, which would send them here again.
  With `projects.hide_from_outsiders`, missing files without a cookie go to the app too.

## 6. Migration
1. **Phase 1** (December 2026): the file page on the app host, on by default with the sandbox; the security review
   recommends a files host for servers open to people outside a trusted team.
2. **Phase 2**: `QABOARD_FILES_URL`, off by default; existing links keep working (the app host redirects documents,
   serves data). Admins of internet-facing servers turn it on; nothing to migrate in storage.
3. **Phase 3**: the security review fails (not warns) on servers with open sign-ups and no files host; the Helm chart
   asks for `ingress.filesHost` when sign-ups are open. Then consider dropping `srcdoc` rendering of users' HTML on the
   app host altogether, and `frame-ancestors` on `/s/` files.

## 7. Open questions
- What `Sec-Fetch-Dest` each browser sends for downloads started with `<a download>` (not checked in Firefox and
  Safari); the web app adds `?download` to its links, so it doesn't matter there.
- How Cantaloupe's error pages are typed (`/iiif/`): if HTML, they echo the identifier.
- Whether some teams embed `/s/` reports in other sites (wikis): what `frame-ancestors` would break.
