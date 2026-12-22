# Warts: further fixes

Found while surveying the code base (October 2026). The first list's items were fixed in the same month (see the
release notes and SECURITY.md); what's below is left, or was found while fixing them. Everything here is a **follow-up**.

- Tags: effort **S** (an hour) / **M** (a day) / **L** (more), and whether the fix changes **behaviour/API**
  (*no change*, *behaviour* = what users or admins observe, *API* = HTTP routes/params/responses, CLI flags, qaboard.yaml).
- Within each section, items are ordered by value/effort. Search for the quoted code: line numbers drift.
- Not repeated here: [known-issues.md](known-issues.md) (site-specific code, ops, EOL images, migrations),
  [TODO.md](TODO.md) (docs and small product items) and [webapp/TODO.md](../webapp/TODO.md) (viewers to check,
  dependencies, performance).

## Security

- **Users' files are served in QA-Board's origin unless admins set `QABOARD_FILES_URL`**. `QABOARD_SANDBOX_HTML` (on
  by default since November 2026) sandboxes their HTML, SVG and XML (`services/nginx/conf.d/qaboard-files.conf`, the
  HTML and plotly viewers); `QABOARD_FRAME_HTML` (December 2026, on with the sandbox) answers top-level navigations to
  them with the file page, under a "who uploaded it" header. Since December 2026, `QABOARD_FILES_URL` serves what
  browsers open in a tab from a host per project on another domain, signed in with a cookie of that host
  (`backend/files_host.py`, `snippets/qaboard-files-host.conf`, [docs/design/user-content-host.md](design/user-content-host.md)). Left:
  - it is off by default: servers that don't set it still serve a user's fake sign-in page on their domain, PDFs and
    images on their own. Phase 3 of the design: the security review fails on open servers without it.
  - what stays on the app's host: the web app's frames of `/s/` (sandboxed: a files host's `SameSite=Lax` cookie isn't
    sent in a cross-site frame), HTML outputs in run cards rendered with `srcdoc` (`HtmlFrame.jsx`), what the viewers
    fetch. `frame-ancestors` on `/s/` and an admin action that blocks a path at once (design §5.5) are to do.
  - projects' hosts are siblings of one site: a page of one project can send requests with another host's cookie
    (`SameSite` doesn't separate subdomains). It can't read the answers (`Cross-Origin-Resource-Policy: same-origin`,
    CORS without credentials), but nothing but those headers stands there; the PSL entry of the design (§5.1) would.
  - files of no project share one host (and so do the folders of each `QABOARD_LOGIN_RESTRICTED_YAML` rule, and a
    Unix permissions root): a page uploaded there reads, as whoever opens it, what that host serves them.
  [M, behaviour]
- **What outsiders can still tell with `projects.hide_from_outsiders`** (`integration_tests/test_access_matrix.py` lists them):
  where `projects.create` lets outsiders create the name, results sent to it can't be refused like a missing
  project; the image server's URLs (`/iiif/`) of a private project's images are refused (403, nginx's
  `/__qaboard/iiif-auth`) while missing images get the image server's 404 (files under `/s/` answer like missing
  ones since December 2026: `X-QABoard-Hidden`, `@qaboard_files_refused`). [S]
- **Thumbnails record what they find for anyone who reads the project**: `GET /inputs/<id>/thumbnail`
  (`remember_file_state` in `api/inputs.py`) marks an input missing, or its folder unreachable, which hides it here
  and in the projects that share it. It is what is on the disk, one input per request, but a viewer of a public
  project can make the server look at its inputs' folders. ("Check files", the same for every input at once, needs
  the developer role since December 2026.) [S]
- **SSH session tasks on servers set up before December 2026**: `POST /api/v1/task/celery/<id>` (`api/tasks.py`, for
  WebCDE) starts a task that holds a Celery worker for any signed-in user: the task has no project to check a role
  against. New servers save `actions.ssh_sessions` off; older ones keep it on until admins turn it off. [S]
- **Anonymous results**: where `ingest.auth` is `off` or `warn` (the default is `token` since November 2026), anyone can send results to any project, and through
  the `qaboard_config` they send, add hosts to the integrations' allow-list or Jenkins jobs that anonymous `qa` may start.
  They can also replace existing runs, sent with a token or not: runs are found by what anyone can read about them
  (`Output.get_or_create`), and the anonymous request repoints the run's folder. Only runs that sent their files over
  HTTP are protected (403 `ingest_token_required`). Per-project ingest policies and CI OIDC trust are milestone M5 (docs/design/user-management.md). [M, API]
- **Who speaks for a project** (`backend/sender_trust.py`, December 2026: a commit's uploaded artifacts belong to
  their sender, the project's configuration follows the reference branch only from owners, service accounts and CI
  jobs verified on that branch). What is left: a developer can still send the artifacts of a commit before its CI
  does, and batches started in between run them (nothing in the web app says who sent a commit's artifacts:
  `data.artifacts_sent_by`); artifacts in a storage shared with clients are the filesystem's to protect; a project
  without a configuration takes its first from whoever sends one; servers that accept results without a token
  (`ingest.auth`) have nobody to tell apart; a CI that sends with a developer's personal token silently stops
  updating the project's configuration (the server logs it, `qa` isn't told); when the CI replaces a developer's
  artifacts, their objects in a bucket stay (unlisted). [M]
- **Batch tokens read the project's results, not only their commit's** (`actor.BATCH_TOKEN_READS`: commits, runs,
  files, inputs, collections): who reads the environment of a batch's runs reads what the requester reads there in the
  project and its sub-projects, while the token lives. Runs compare with other commits (bit accuracy, `qaboard.runs()`)
  and a monorepo's batch runs its sub-projects'; whoever wrote the commit's code usually reads them too (grants on a
  project cover its sub-projects), except a sub-project made private under an internal project. [S]
- The image and webhook proxies only check certificates with `web.proxy_verify_tls`, saved on when a new server's first
  admin is created (first_admin.py `NEW_SERVER_SETTINGS`). Older servers keep it off until admins turn it on. [S, behaviour]
- **Data folders widen what an admin session can read** (`backend/data_folders.py`) on servers set up before
  `storage.data_roots_required` existed, without `QABOARD_DATA_ROOTS` (or with `QABOARD_DATA_ROOTS_REQUIRED=false`): a stolen admin session can add a
  folder anywhere but `/`, the system's folders (`SYSTEM_DIRS`) and the server's own ones, and read what the backend's
  account can read there. Admin → Settings warns. Newer servers require the roots (`storage.data_roots_required`, saved
  at setup). Files in a data folder follow `QABOARD_LOGIN_RESTRICTED_YAML` paths and Unix permissions, not a project's
  visibility. [S, behaviour]
- The GitLab "play job" endpoint plays the jobs listed in the qaboard.yaml of the project, of the commit, or of its
  batches (`gitlab_job_declared`, like the web app shows them): batches' configurations come with results, so where
  `ingest.auth` lets anonymous results in, anyone can add a job name that a developer then plays by clicking it. The
  webhook proxy trusts the same configurations. [S, behaviour]
- SIRC's `metabase.yml` (its site repository, qaboard-site-sirc) has default passwords (`metabase`, its database and backups) and publishes Metabase's
  database on 5434 of docker-prod-srv-1. Read the password from `.env` (`MB_DB_PASS`, `POSTGRES_PASSWORD`) after an
  `ALTER USER metabase PASSWORD ...`, and drop the port (or bind it to 127.0.0.1) once nobody connects from elsewhere. [S, behaviour]
- **pgAdmin** (`dpage/pgadmin4:9`, unpinned): since 9.18 it only signs `X-Pgadmin-User` in to a *webserver* account,
  from `WEBSERVER_TRUSTED_PROXIES`. `services/pgadmin/entrypoint.sh` makes that account (named like the default one,
  so it shares its storage folder and `.pgpass`) once pgAdmin is up, in the background: for the first ~30 s after
  a container starts, admins get pgAdmin's sign-in loop. A later pgAdmin that changes `setup.py add-external-user`
  or `load-servers --auth-source` breaks it again: pin the version, and set `WEBSERVER_SHARED_SECRET` (nginx sends it
  in `X-Pgadmin-Webserver-Secret`, services/nginx/snippets/pgadmin.conf). [S, no change]
- **`scripts/dev.py` servers can be signed in to by others**: they listen on loopback only, but with fixed credentials
  (admin `admin`/`qaboard-dev`, PostgreSQL `qaboard`/`password`): other users of a shared machine can sign in as
  admin. Fine on a laptop or a container. Next: a random admin password saved in `.dev/` (0600) and shown by
  `status`, once agents' docs stop relying on the fixed one. [S, dev only]
- **`json_typeof(jsonb)` in the `public` schema** (migration `d3f5b7c9e1a4`), for older versions' queries during a
  rolling deploy or after a rollback. It doesn't shadow the built-in (other argument type), but on PostgreSQL < 15
  every role can create functions in `public`: databases shared with other roles (e.g. a BI tool's) should
  `REVOKE CREATE ON SCHEMA public FROM PUBLIC`. Drop the shim in a later migration once no older version runs. [S]
- **Connected apps (OAuth, `backend/oauth.py`)**: no dynamic client registration (RFC 7591) yet: MCP clients that
  require it can't connect. The audience of a token is decided by its resource's path (`/mcp` or not), not its host:
  an app that asks for another server's URL gets a token for our API, which it could ask for anyway (no other server
  trusts QA-Board's tokens). The MCP server accepts the apps' tokens for the API too (they read more than it does).
  Two refreshes with the same refresh token at once (an app without a lock) revoke the grant, as RFC 9700 asks: a
  grace period would be kinder; left out on purpose, as it weakens reuse detection. [M, API]

- **Servers with `storage.shared_folders` on (the default) trust whoever sends results with the storage**: a run
  says which folder of the storage roots is its own, a commit where its artifacts are (`output_directory`,
  `artifacts_commit` in api/outputs.py, only checked by `check_storage_path` and `uploads.overlaps_uploads`), and a
  project's *qaboard.yaml* which folders are its own. Its sender then reads that folder through the run's endpoints
  (manifest, thumbnails, exports), and deleting the run deletes its files, whoever's they are. The admin docs say to
  turn it off when users don't trust each other (uploads.mdx "Keep it safe"), and new servers set up for several
  organizations save it off (first_admin.py `PROFILES`). Servers of one organization keep it on: the documented install
  shares a storage with its runners, and `qa init`'s qaboard.yaml sets `storage: /mnt/qaboard`, which a server
  without shared folders refuses (`qa` then says to set `storage: upload`; it doesn't fall back to uploads). Next:
  check those folders against the project's own storage settings. [M, behaviour]
- **Servers set up before December 2026 let any signed-in user list their users** (`users.directory: everyone`,
  `GET /api/v1/directory?q=`: names, pictures, matched on emails too) and **tell outsiders which projects exist**
  (`projects.hide_from_outsiders` off: 403 vs 404, refusals list owners). New servers save both (first_admin.py
  `NEW_SERVER_SETTINGS`); Admin → Security flags them on the others. [S, behaviour]
- **What outsiders learn on servers whose users don't trust each other** (December 2026 audit; fixed then: the same
  404 for runs, batches, milestones and collections that exist and can't be seen as for missing ones, public ids of
  runs, `projects.hide_from_outsiders`, `users.directory`, avatars only with their hash, `/health` without the
  database's error). What is left:
  - **`GET /api/v1/config` still tells anonymous callers a little of the setup** (`SIGNED_IN_ONLY` in `api/api.py`
    leaves out path mappings, git hosts, annotation sources, pip requirements, the avatar and WebCDE URLs, the server
    actions, and the image servers where sign-in is required): the Sentry DSN and PostHog key (meant for browsers: the
    web app reports from the sign-in page), `ingest.auth`, `runs.local_changes` and whether uploads are on (`qa doctor`
    reads them without a token, and ingest's refusals say as much). Anonymous visitors of public projects get git links
    from the projects' data only, so a project without push webhooks nor `project.url` links to gitlab.com for them
    (webapp `git.js` `default_git_hostname`). [S, behaviour]
  - **Names that are taken**: where outsiders may create projects in a namespace (`projects.create: anywhere`), the
    New project dialog and ingest must say that a name is taken, even with `projects.hide_from_outsiders`: an inherent
    oracle. Namespaces are visible, with their owners when people ask to create there. [S, no change]
  - **Integer ids are still in answers** unless `api.hide_integer_ids` is on (`docs/design/public-ids.md`), next to
    the public ids of runs, batches, users, milestones and the other objects: who can read an object learns its
    sequential id. Off on new servers too: released `qa` (1.2.0, November 2026, and older) send no `qaboard/`
    User-Agent, so the server can't tell them from scripts and doesn't refuse them (`integer_ids.outdated_client`):
    they get public ids where they expect integers, and fail. Only `qa` from master sends it, with `X-QABoard-Ids`.
    Save the setting on new servers once a `qa` that sends them is released and older ones are rare (or refuse
    requests without the header on the endpoints only `qa` calls). Bodies sent by older clients (a collection's
    `inputs`, exports' `ids`) carry integers too. [M, API]
  - **Rows from before public ids** keep their integer id in links and answers until an admin runs the `public_ids`
    job; rows created by older servers while it runs need it again (it says how many are left, per table, and
    Admin → Overview warns with `api.hide_integer_ids` on). [S]
  - **Integer ids of tables without public ids**, even with `api.hide_integer_ids`: the ids of a job's errors
    (Admin → Jobs) and the admins' own tables (storage scans and locations, OAuth apps, job schedules, group rules).
    Only admins see them, and they see counts anyway. [S, API]
  - **Totals where no project is private**: storage and activity totals cover the projects a user can see, which is
    every project of a server without private ones: any signed-in user then reads the server's size and growth.
    `projects.hide_from_outsiders` doesn't change it: only private projects do. New servers set up for several
    organizations save `projects.default_visibility: private` (first_admin.py `PROFILES`); those of one organization
    `internal` (or keep `public`), and older servers shared by several organizations should choose `private`
    (Admin → Security says so). [S, behaviour]
  - **Images under `/iiif/`** of a private project are refused (403) while missing ones get the image server's
    404 (files under `/s/` answer alike with `projects.hide_from_outsiders`). Run folders' paths name the project and
    commit, to whoever has the URL. [S]
  - **Response times** differ between existing projects (access checks, queries) and missing ones. [S, no change]
  - **Paths in answers**: runs' `output_dir_url` and the upload folder (`QABOARD_UPLOAD_ROOT`) are shown to whoever
    reads the run, which also tells the server's storage layout. [S, no change]
- **Agents that aren't developers just stop** (agents.py `AGENT_PERMISSION`, `runs.ingest`): migration 9d1e4c7a2b35
  made developers the agents set up as viewers, from their own grants only. One that was a viewer through a group, the
  project's visibility, or a token pattern like `acme/cam*` gets no batches and leaves the project's agents: people see
  "no agent". `qa agent run` says it when it starts (`agents.not_allowed`), not when the role changes later. [S, behaviour]
- **Personal namespaces are named after user names**, first come, first served (like GitHub): reserved names
  (`projects.RESERVED_NAMES`, `namespaces.reserved`) and names that differ only in case from an existing namespace
  are admins' only, but any other name goes to the first to sign in with it. User names aren't de-duplicated across
  sign-in methods: whoever takes `acme` first (local sign-up, GitHub) stops another provider's `acme` from signing in
  (`account_exists`) until an admin links or renames. A scheme apart for personal namespaces (e.g. `~alice`) would end
  the collisions, at the cost of existing ids and links. [S, behaviour]
- **Sign-up says when an email has an account** where it doesn't confirm emails (`auth.signup_verify_email` off: "This
  user name or email is already used", `api/auth.py` `signup`), one guess per request, within the sign-up limits.
  Where it does, it answers like for a new account and tells the email's owner (`email_verification.send_taken`): the
  account saved without its email keeps the user name until its link would have expired. User names are public
  (projects' namespaces), so sign-up always says when one is taken. [S, behaviour]
- **Personal milestones are unlisted, not private**: whoever reads the project opens them from their link, by design
  (people share these links), and their numbers are counted per project, so easy to guess. A link with the public id
  instead of the number would make them hard to find. [S, behaviour]
- **Sign-up floods**, past `auth.signups_per_day` (`backend/sign_in/signup_limits.py`): the cap (twice the limit) counts
  in Redis, per process without it; the admins' "digest" is the day's first held request, not a list sent later; and
  accounts that wait because of the access policy (`approval`, `domains`) are neither capped nor quiet: one
  notification each. [S, behaviour]
- **Apps known by their URL** (`backend/oauth_client_metadata.py`, December 2026): they are all public clients.
  ChatGPT's document prefers `private_key_jwt`; we only offer `none`, which it also supports: verifying its signed
  assertions (its `jwks_uri`) needs a JWT library the backend doesn't have. An app admins revoked can't be allowed
  again (its row stays revoked, like registered apps'), short of the database. With `*` in
  `oauth.client_metadata_hosts`, unauthenticated authorization requests make the server fetch documents from any
  public host (5 kB, no redirects, not cached until a user allows the app): limited only by the API's rate limits.
  [S, behaviour]

## Backend
- Limits (`backend/limits.py`): new runs per project and day are counted when a run is created, before its commit:
  a request that fails afterwards still counts. Without Redis each process counts on its own (the limit is looser).
  Requests are counted per person in fixed minutes (twice the limit can pass across two minutes), anonymous
  clients per address (people behind one address share it; `QABOARD_TRUSTED_PROXY_HOPS` must be right behind an
  ingress), and a run's file uploads count like any request: a batch of many small files waits. Nothing limits
  accounts per client. The web app shows no usage of the limits per day and minute (runs per person and month: Storage
  usage → Quotas). Runs per person and month: results sent without a token (`ingest.auth` off/warn) count for no
  one; people are counted from when a limit applies to them; no email at 80% (only `qa`'s warning); `run_counters`
  keeps a row per counted person and month, never cleaned (small). [M, behaviour]
- Maintenance (`backend/maintenance.py`, December 2026): read-only mode refuses by method (POST, PUT, PATCH,
  DELETE, with a list of exemptions): GETs that write still do (sign-ins' callbacks, caches), a `POST` that only reads
  and isn't in `ALLOWED_WHILE_READ_ONLY` or marked `@reads_only` is refused. Heartbeats and progress are refused too:
  `qa` doesn't retry them, runs only catch up at their next report. The backend doesn't start while its database is
  down (`Base.metadata.create_all` when it's imported): nginx answers `unavailable` meanwhile. The web app learns of a
  new banner or read-only mode when it fetches the config again (up to 5 minutes), or at a refused change. In the web
  app read-only mode is handled in the HTTP layer only (a banner, failed actions say why): buttons that change things
  aren't disabled. Turning read-only mode on with `QABOARD_READ_ONLY` isn't in the audit log (settings saved in the
  page are). [M, behaviour]

- **celery is held at 5.6** in backend/uv.lock, with kombu, amqp, billiard and click-repl: 5.7 still pulls
  python-dateutil back to 2.9 (checked November 24). Retry `uv lock --upgrade-package celery` when its constraints
  relax. [S, no change]
- **sentry-sdk is held at 2.x** in both uv.lock files: 3.0 is a major release, not yet reviewed. [S, no change]
- The backend still uses ~220 legacy `Model.query` calls: SQLAlchemy 2.1 keeps them, but `select()` is the way
  forward if a future version deprecates them. [L, no change]
- **History page with outputs** is ~1.4 s and 20 MB for 25k outputs (backend/benchmarks/bench_api.py, 2.5 s before
  outputs were serialized from SQL rows, `outputs_of_batches` in models/Output.py). What's left: aggregating 6 metrics
  (~0.7 s, see "Aggregated metrics" below), serializing (~0.4 s) and `ujson.dumps` (~0.15 s). Trimming what's sent, or
  paginating outputs, needs the web app's history to change. [M, API]
- **A worker's restart can drop a request** (seen once in CI's rolling deploy test: one 502 in 44,419 requests, while
  nothing was deployed; nginx logs "upstream prematurely closed connection"). Workers restart every ~1000 requests
  (`max-requests` in `backend/uwsgi.ini`) and have several threads: likely another thread accepted a request as the
  worker exited. nginx sends GETs to another replica, not POSTs. Restarting less often, or on memory only
  (`reload-on-rss`), would make it rarer: check first that memory stays flat. [S, needs measuring]
- `trigger_jenkins_build` holds a uwsgi worker for 5-30 s (sleeps, then polls Jenkins' queue). The status check
  (`jenkins_build`) follows queue items since December 2026, so the trigger could answer with the queue item right away. [M]
- Commit search uses `ILIKE` over the project's commits (~40 ms for 5k commits). For projects with 100k+ commits, add
  `pg_trgm` GIN indexes on `message`/`branch` (needs `CREATE EXTENSION pg_trgm`). [S]
- **Aggregated metrics are the main cost of the commit lists**: in bench_api.py, "commits: last 3 days + metrics"
  (327 commits, 187k runs, 4 metrics) takes 1.2 s, 1.55 s on the table the migration left bloated (2-2.2 s while
  `outputs.metrics` was JSON text, before d3f5b7c9e1a4). ~0.9 s are `batches_stats`'s query: reading the 4 keys from
  the JSONB (~0.3 s), converting them to numbers (~0.25 s), the medians (~0.15 s). Aggregates computed once when a
  batch's runs end, kept in the batch, would remove it. [L]
- The JSONB migration (d3f5b7c9e1a4) adds a `json_typeof(jsonb)` function, so that older versions' queries keep
  working on the converted column (rollbacks, rolling deploys); models/Output.py adds it to new databases. Drop both
  once versions from before November 2026 are no longer supported. Metabase questions written with `json_*`
  functions on `outputs.metrics` need `jsonb_*` now. [S]
- Project ids and clones are not qualified by host: two hosts with the same `group/repo` share a project. Tokens are
  shared by all users (no per-user OAuth). See docs/git-hosts-roadmap.md. [L, behaviour]
- **Namespaces aren't tied to the git host's groups**: whoever first creates `group/repo` in QA-Board has the server clone
  the repository `group/repo` with its tokens (`git.clones`, off by default), and show or start its CI jobs
  (`actions.ci_jobs`). Real fixes: prove the group is yours (signing in with the git host, a CI job's identity, a
  GitHub App), or a git token per project in its secrets. [M, behaviour]
- **Clones could go** (`git.clones`, `git_utils.Repos`): only cleanups need them to be right, for the commits of
  `project.milestones`. `qa` could send these with results, from the user's own checkout. [M, behaviour]
- Gitea's avatar URL, the Bitbucket signature header and the Gitea/Bitbucket payload fields were written from their docs
  and tested on sample payloads only: check them against real servers. [S]
- **Milestones the cleanups can't see**: personal milestones that versions before the milestones table kept in
  browsers are moved to the database (`POST /api/v1/milestones/import`) only once their owner opens the web app in that
  browser: until then, *Delete old results* doesn't know them. Deleting a user leaves their personal milestones without
  owner (`user_id` `SET NULL`): they are still protected, but nobody sees them in the lists anymore. Re-running a
  milestone's batch with `--action-on-existing run` replaces its runs. [M, behaviour]
- The ci_commits `deleted` column was renamed `artifacts_deleted` (c4e6a8b0d2f3): the API sends both. Drop
  `deleted` from `CiCommit.to_dict` and openapi.yaml once clients older than January 2027 are gone. [S, API]
- Projects' lifecycle (backend/projects.py, user-management.md Appendix G): archiving is per project id, sub-projects
  of an archived project still take results; `/api/v1/projects` lists commitless projects only when created with
  New project (old webhooks created many commitless sub-projects); namespaces have no page of their own: members are
  given on the prefix from a project's Access tab. A failed ingest after the creation check rolls the project back
  with it, but endpoints that commit something before failing would keep an empty project. [M, behaviour]
- Notifications (`backend/notifications/events.py`, `notifications.rules`): sent in a thread after the commit, no
  delivery state and no retries: a failed one is only logged, and one in flight when a process stops (deploy) is
  lost. A thread per commit that recorded audit events, even with no rules (the rules are read in it: no SQL in
  `after_commit`). `auth.first_login` is any sign-in with `last_login_at` unset; the upgrade
  (migration `c5e7a9b1d3f4`) set it from identities, sessions and sign-in events, else from the creation date for
  accounts older than the audit log: those an admin created then, that never signed in, won't be notified. No
  per-project filter. Emails of the default rule are skipped with a warning without SMTP. Requests decided by projects'
  owners (project access, member storage) are still emailed by `sign_in/access.py` `notify`, outside the rules.
  `QABOARD_ACCESS_REQUEST_WEBHOOK` is a hidden rule until removed. [S, behaviour]
- The analysis of image values (`backend/image_analysis.py`, `/api/v1/output/image/analysis` and `/highlight`) reads the
  whole view in the request: ~1 s and a few hundred MB of temporaries per 100 MP of 16-bit values, in a uWSGI worker,
  uncached (panning back computes it again). No cap on the view's size yet: sample rows past N pixels, or cache by
  (image, region, layout). Floats' percentiles come from 65536 bins (exact for 8/16-bit integers). Without the site's
  reader, 16-bit color PNGs are read by FFmpeg (PyAV) and color TIFFs by tifffile (`backend/images.py`); whether the
  site's reader keeps 16-bit color PNGs/TIFFs wasn't checked. [M, performance]

## The settings API (`qa api`, `backend/openapi.yaml`, December 2026)
Found while documenting every admin and settings endpoint for scripts and agents. The API works, but its shapes
vary by page: a refactor for coherence is open (breaking: the web app and `qa` must change with it).
- **Errors rarely carry a `reason`**: most 400/404/409 in admin.py, admin_access.py (`access_error` drops it),
  admin_settings.py, admin_sign_in.py, admin_jobs.py, project_settings.py, quotas.py, tokens.py (`token_request`),
  service_accounts.py, sign_in.py only say `error`. Some add `field` instead, `approve_device`'s 409 says `status`.
  Agents read the text fine, scripts can't branch on it. [M, API]
- **What writes answer**: deletes answer `{"status": "OK"}`, `{"deleted": id}`, `{"status": "OK", "runs": n}` or
  the revoked object; creating a user answers `{user, password}`, updating it the bare user; adding a group member
  `{"status": "OK"}` with 201; jobs come bare or as `{"job": ...}` (scans' delete and import-runs); CI trust changes
  answer the whole service account; saving a bucket answers 200 even when it creates one. [M, API]
- **Verbs**: updates are POST on the item (PATCH also accepted for OAuth clients and collections); some deletions
  are `POST .../delete` (storage.py, scans' files) next to DELETE elsewhere; quotas are removed with `remove: true`;
  a bucket is changed through `POST /project/storage` with `id` or `POST /project/storage/{id}` (which also
  toggles and re-tests). Server-wide and group buckets live under `/project/storage?scope=`. [S, API]
- **Pagination**: `limit`/`offset` with `total` (users, tokens, storage items), `before_id`/`next_before_id` (audit,
  jobs), silent caps elsewhere (access requests 200, grants 1000, scans 50, storage lists 500/100/20/10), none for
  groups and schedules. Exports: usage's `format=json` is NDJSON (default CSV), the audit's is `format=jsonl`. [S, API]
- **Small inconsistencies**: users are a name in some answers (buckets' `created_by`, quotas' `decided_by`, the
  gate's `by`, jobs' `created_by` label) and an object elsewhere; the project is a
  query parameter for reads and a body field for writes, comma-separated in storage.py, `filters.project` in its
  preview; `/admin/audit/actions` (strings) vs `/audit/actions` (labels); two ways to order sign-in methods
  (`/admin/sign-in/order`, `auth.provider_order`). [S, API]
- **Grants**: `POST /admin/grants` only gives roles on all projects, but `DELETE /admin/grants/{id}` deletes any
  grant, a project's last owner's included (as admins may on the project's Access page). [S, behaviour]
- **Audit gap**: changing a service account's role only records `grant.*`. [S, audit]
- **Credentials stay in the web app**: access tokens, service accounts and the CI jobs they trust are
  `session_required`, so an agent setting up a project's CI still needs a person in the web app for those. Opening
  them to admin-scoped tokens (audited) is a decision, not a fix. [S, decision]

## CLI
- Tests and `qa`'s process-wide state: what a run keeps for the process is reset by `qaboard/_testing.py`
  `reset_process_state()`, which the tests' in-process `qa` helpers call. A new global still has to be added there by
  hand (rule in `qaboard/CLAUDE.md`), and `qaboard.config`, `qaboard.api` and `qaboard.qa` still read the project and
  the server when imported, so the tests that need another one reload them. Both would go if that state lived in an
  object `qa` creates per invocation. [L, no change]
- Reruns' directories (qaboard/attempts.py): `qa batch` writes *latest_attempt.txt* when it reserves a new attempt
  (`reserve_or_keep`), before the job starts. While the job waits in a queue (LSF...), or for good if it never starts
  (batch killed, job lost), `latest_dir()` and its readers (`qa batch --list-output-dirs`, `qa get output_dir`,
  `qa check-bit-accuracy`, run.py's `RunContext`, scripts reading the pointer) get the new, empty directory, while
  the complete results are still in the previous attempt. Why it isn't a quick fix:
  - `qa batch` matches the server's runs to its own by directory (`url_to_dir(o['output_dir_url']) ==
    run_context.output_dir`, after `latest_dir`): the server records the reserved directory for pending runs, so a
    second `qa batch` would stop seeing them pending, and start them again, unless the pointer says so, or matching
    is by run id.
  - The job's `qa run` must get the attempt `qa batch` picked: the command line is the only channel every runner has
    (local, lsf, celery, dask, kubernetes, a site's windows), but a new `qa run` option breaks workers and Windows nodes with an
    older `qa`, and `VAR=x qa run` isn't valid in cmd.exe. Then `qa run` writes the pointer when it starts.
  - `_next_attempt` skips the directories that exist (runners' logs create them before the job starts): it would
    have to skip only those where a run started, and two attempts queued at once must not move the pointer back.
  Tests need: a queued job (pointer still on the previous attempt, which `--list-output-dirs` gives), its start
  (pointer moves), a job that never starts, two batches submitting the same run. [M, behaviour]
- Batches from a computer are named after the login on it (`@$USER| <label>`, `QA_USER` overrides, qa.py's
  `batch_label`), not after the account `qa auth login` signed in to: a shared or root shell gives `@root| default`
  while the run's `submitted_by` is the signed-in user. Using the token's user needs a `/auth/me` call before every
  run and changes the folders runs are saved in (`{user}` in storage paths), so existing local batches would split.
  Found by an agent integrating a project from the docs only (November 2026). [M, behaviour]
- Logs (qaboard/log_setup.py): config resolution happens on import of qaboard/config.py, before `-v` is parsed and
  logs are set up: `qa -v` logs a summary of what it resolved, not each step, and the commit git can't read there is
  still a `print` under `QA_VERBOSE` (a log record would have no handler yet). [S]
- Messages left out of qaboard/ui.py's style: the SDK's `[ERROR] The run failed.` (active_run.py, asserted by
  tests/test_active_run.py), the `[qaboard] ...` lines that go to workers' and pods' logs (dask_runner.py,
  batch_log.py, the Kubernetes runner's pod script), the output of `bkill`/`scancel`... that the LSF and dask runners'
  `stop_jobs` print on stdout (the server calls them in-process), the integrations' own prefixes (`wandb: WARNING`),
  site_config.py's warnings about secrets files (read when qaboard is imported) and sentry_utils.py's. [S, no change]
- `look_at_output` (qaboard/evidence_outputs.py) reads files of a format whole up to 32 MB (decompressed too), but the
  parsers have no limit of their own: a 32 MB folded profile of short unique stacks, or a series.jsonl of many keys,
  still takes a few hundred MB while it's compared. series.py's `parse_series` keeps only numbers (or gaps) in a
  series.json's values, min and max; the web app's (webapp/src/viewers/series/series.js) keeps what the file says. [S]

- From the state machines audit (November 2026), not fixed yet: `sys.exit(1)` outside a `with qaboard.start_run()`
  ends the SDK run as succeeded: Python passes no `SystemExit` to `sys.excepthook` and no exit code to atexit hooks
  (wrapping `sys.exit` would miss `raise SystemExit` and `exit()`); `qa optimize`'s `optimization_status` stays
  "running" after a SIGKILL. [S, behaviour]

## Runs created from code (`qaboard.start_run()`, November 2026)

`qaboard/active_run.py`, `qaboard/series.py`. Design: `docs/rfcs/python-sdk-runs.md`. Follow-ups (a
run-centric page, screenshots for the docs, gaps against experiment trackers): `docs/rfcs/python-sdk-runs-follow-ups.md`.

- Verified end to end only without a shared storage (CI's `docker` job, `.github/scripts/uploads_e2e.py`); with a
  shared storage, the SDK's tests use an HTTP server that records requests, the backend's mock the database. In
  Jupyter, checked by hand (November 2026: `jupyter nbconvert --execute`, ipykernel 7.4, against the tests' fake
  server): a cell run twice ends the first run, a run left running ends with the kernel, each cell's output shows
  under it. Not on Windows, or with a site package. [M, no change]
- Without `project.reference_branch`, the reference is the repository's default branch: the git server's webhooks', else
  the first one a run sends (`project_default_branch`, kept in `project.data.git`), else `main`
  (`backend/backend/reference_branch.py`, `qaboard/config.py reference_branch`). A renamed default branch isn't
  followed, and clients without `origin/HEAD` (a fresh `git init`, some CI checkouts) say `main`, while the server may
  know another. Runs outside git all go to one placeholder commit per user, `<local:user>`, which compares with
  nothing. [S, behaviour]
- Distributed trainings that start the script once per GPU must call `start_run()` in one process only: each call is
  a new attempt, that removes the previous one's files. Forked workers that log are ignored, with a warning: their
  values never reach the run. [M, behaviour]
- A process that changes directory to another project keeps the first one's settings: `qaboard/config.py` reads the
  project once, when imported (the commit is read again for each run). The SDK shares `qa`'s definitions of what is
  sent and where runs are saved (`qaboard/payloads.py`, `config.commit_data`, `read_commit`, `commit_outputs_dir`). [S, behaviour]
- `capture_output` saves what Python prints, not what C libraries write to the file descriptors, unlike `qa run`. [S, behaviour]
- `ActiveRun.run` is a `Run`, whose `log_metrics()` is the script route, refused for running runs: two
  `log_metrics` that look alike. [S, behaviour]
- Hiding **Logged series** in the View options stops the cards' series plots, not the series behind the **Logged
  media** timeline: a card that shows its media still fetches (and, while the run goes on, polls) its series file. [S, behaviour]
- `finish()` hashes every file of the run's folder for the manifest, like `qa run`: slow with tens of GB of
  checkpoints. [S, behaviour]
- `qa sync`: a run left alone because a newer attempt reached the server keeps its *.qaboard/unsent.json*: each
  `qa sync` says it again. [S, behaviour]
- `qa sync <folder>` only sends runs of `start_run()` (and `qa upload`, the W&B and MLflow shims): a `qa run` whose
  server was away has no *.qaboard/unsent.json*, and `qa sync --input` sends its metrics only, to a server that knows
  the run. A run that never reached the server isn't listed anywhere but on the machine that has its folder: nothing
  tells the web app or the person that runs are waiting, beyond what the run printed. [S, behaviour]
- The **Runs** page is in the sidebar and the command palette only for projects with runs from code
  (`data.has_runs_from_code`, set when such runs arrive; the migration back-filled runs since October 2026) or with
  `project.home: runs` (`has_runs_page` in `webapp/src/runs/state.js`). Projects whose runs all come from `qa run` reach
  it only by its address or the Summary's "All the runs of ..., across commits" link, though it lists their runs too.
  By design; the docs say it (`user-guide/runs.mdx`). [S, behaviour]
- No screenshot shows plotting by epoch (`start_run(x=)`): the demo trainings (`docs-media/demo/training_runs.py`)
  don't log with an axis. `runs/by-epoch` is planned in `docs-media/shots.yaml` once they do. [S, docs]
- Every logged series is a metric by default (its last value), the learning rate too: projects with hundreds of
  series get hundreds of metrics (`summary="none"`, or per series). [S, behaviour]
- The web app shows cards in **Visualizations** for projects without visualizations only when a run of the batch
  was started from code (`data.sdk`): a `series.jsonl` written by another program needs an `outputs.visualizations`
  entry. [S, behaviour]
- The Summary's comparison of runs' series (`SeriesComparison.jsx`) downloads one `series.json` per run, up to 40,
  only for runs started from code; averaging the runs of a group (mean and spread over seeds) isn't done. [M, behaviour]
- Series axes (`set_axis`, `start_run(x=)`, W&B's `step_metric`): *series.json* keeps a series' x only for its
  declared axis. Another series picked in the web app's axis menu is matched by step (`at_steps` in
  `webapp/src/viewers/series/series.js`): exact until that series is downsampled (~1000 points), then the mean of
  its bucket, e.g. a fractional epoch at an epoch's boundary. Points logged before the axis was declared have no x
  (a gap). `qa mcp`'s series comparisons (`evidence_outputs.py`) are by step only. [S, behaviour]
- In notebooks, `capture_output` wraps `sys.stdout` and `sys.stderr` until `finish()`: what every cell prints meanwhile
  goes to the run's log.txt too. The wrapper passes ipykernel's `set_parent()` on (`TeeStream.DELEGATED`), not other
  attributes of the stream it wraps. [S, behaviour]
- Two ideas of "in the CI": `config.is_ci` reads `CI` and `GIT_COMMIT`, `run_context()` also the variable of the providers
  that don't set `CI` (Jenkins, Azure Pipelines, TeamCity). There, without either, a run goes to the person's own batch
  (`@user| ...`, "outside the CI") yet is sent with origin `ci`, which the Runs page hides by default. Making `is_ci`
  follow would move results to the shared storage and the CI's batch, also for people's runs that a Jenkins node
  executes: decide first. [S, behaviour]

## Inputs and collections (`backend/input_catalog.py`, `qa inputs add`, November 2026)
Design: `docs/design/inputs-and-collections.md`.

- The roadmap calls inputs and collections experimental, but `user-guide/inputs-and-collections.mdx` and `inputs.mdx`
  have no `:::caution[Experimental]` (STYLE.md). Decide which is right. [S, docs]

- Input metadata is shared by the projects of the input's scope (`test_inputs.data.metadata`; every project of the
  server unless `inputs.shared_by: namespace`, `backend/input_scopes.py`): `POST /inputs` (`qa inputs add`,
  `qaboard.inputs.add(metadata=)`) merges what it's sent, so a developer of one project can change the metadata other
  projects see for an input they share, until their next run sends its own (runs replace it, `api/outputs.py`). It is
  audited (`input.add`, `with_metadata`). New servers set up for several organizations save `namespace`
  (first_admin.py `PROFILES`); those of one organization share them by server: `namespace` can't be undone once a
  server has inputs, and makes results need a token even where admins chose `ingest.auth: warn`. Per-project
  metadata, or only adding keys, when metadata becomes filters. [M, behaviour]
- Inputs' metadata has two filter forms, both SQL in one query (`input_catalog.InputFilters`): `only`/`exclude`,
  batch files' filters (`input_collections.match_sql`, checked against `iterators.match` by
  `backend/integration_tests/test_input_filters.py`), that scripts send; and the web app's `meta` (exact values to
  tick, ranges), tied to the facets' counts. The web app could send `only` once facets count like it matches (any
  case, wildcards). Values that are lists or mappings match patterns by their JSON text, written differently by
  Python and PostgreSQL. [S, API]
- A filter that is a value, not text, compares like Python in batches (`iterators.match`: `hdr: 1` matches `true`, and
  `changed: true` matches `1`), like JSON on the server (it doesn't). Making batches strict would silently empty those
  of projects whose `metadata()` returns 0 and 1: warn first. [S, behaviour]
- Batches filter on what the entrypoint's `metadata()` returns now, `qaboard.inputs.find()` on what the server
  stored from earlier runs and registrations: they differ until runs send the new metadata. [S, behaviour]
- Inputs' dates (`backend/input_dates.py`): raw formats' headers, videos' creation time and the EXIF of objects in
  buckets aren't read (Recorded is then the file's date, unless the metadata has one); site decoders could give a date with the thumbnail. PNGs whose
  EXIF is after the pixels are skipped: Pillow decodes them to read it. `qaboard.inputs.find()` can't filter by date. [S, behaviour]
- Sidecar rules are per site (`QABOARD_INPUT_SIDECARS`), not per project: a project with its own conventions needs
  them in qaboard.yaml, which the server would read from the commit's artifacts. [M, API]
- Thumbnail decodes: the semaphore is per process and uWSGI has as many threads as `QABOARD_THUMBNAIL_DECODES`, so
  `Busy` (503) never fires and N processes decode N×4 raws at once (big files, one per process: still N at once);
  warming covers only `POST /inputs`, not inputs that runs record. Decoder errors are no longer cached as "no
  thumbnail" (`DecodeFailed`, 15 minutes), but nobody sees them in one place: a server-side record of failures by
  format and decoder, on an admin page with the unreachable folders, would. Site decoders read the whole file before
  `from_pixels` subsamples it (400 MB for a 200 MP raw): reading a strided view (a memmap) would be much cheaper. [M, ops]
- "Not on the server" is learned as thumbnails and "Check files" find unmounted folders: until then, a new
  unmounted home lists its inputs (placeholders say why). A folder deleted right under a storage root counts as
  unmounted, not as deleted files: hidden either way. [S, behaviour]
- Pages are `OFFSET`s of a list that moves (new runs bring inputs to the top of "Last used"): inputs can show twice or
  be skipped while scrolling. Jumping to the end of 30k inputs loads every page before it (the grid now asks for the
  pages up to the rows in view, one after the other). Keyset cursors, and pages fetched by the rows in view. [M, perf]
- `input_runs` and `input_batches` (the viewer's "Recent runs" and "Batches that ran it") each read every run of the
  project on the input: ~0.4 and ~0.6 s for 600k runs. Runs in other projects cost little (measured with 1M):
  PostgreSQL starts from the project's batches; hashing them like `HIDDEN_SQL` was slower. [S, perf]
- "Batches that ran it" tells which batches *ran* on an input, not which batch files *list* it: a batch that never ran,
  or shared batch files of another repository, don't show. Saying "used in `qa/batches.yaml`, batch `night`" needs the
  server to read each commit's batch files (it has them for commits with artifacts) and resolve their inputs. [M, feature]
- The Inputs page's tree asks for a folder's subfolders when it's opened (`facets=folders`, one query per open folder,
  again when a filter changes): fine for a few open folders, slow with dozens on 100k inputs. [S, perf]
- `?database=` still filters (older links), but the web app no longer offers it, nor shows databases: only full
  paths and their folders. Remove the parameter and the `databases` facet once no link uses them. [S, API]
- The metadata facets are counted from `input_metadata` (rows kept by triggers, `backend/metadata_sync.py`) in a store
  per scope and process (`backend/metadata_store.py`, 36 MB for 2M rows, shared through Redis; `QABOARD_METADATA_STORE=0`
  counts in SQL; a failure to build or count falls back to SQL). Each version of a scope's inputs and metadata, it is
  built again (~2 s for 2M rows, ~350 MB at its peak) in the background, in a thread of the web process that got the
  request (`backend/background.py`), while requests count with the previous store (`stale`): a project whose CI adds
  inputs every few minutes rebuilds it at each visit, and filters ticked meanwhile are counted without the new inputs'
  metadata. An update of the arrays instead of a rebuild would fix it. Scopes above `QABOARD_METADATA_STORE_MAX_ROWS` (5M) are counted
  in SQL from the same rows: ~1.35 s for 2M rows. [M, perf]
- `metadata_values` and `metadata_keys` are never pruned: values no input has anymore stay (a float per input per run
  that writes metadata: ~50 bytes each). Delete those without rows when it matters. Keys longer than 1000 bytes and
  values longer than 200 characters aren't kept (the facets never listed such values; filters still compare
  `test_inputs.meta`). Log histograms compute ln() with Python's libm in memory and PostgreSQL's in SQL: a value
  exactly on a bin's edge could land in the next bin. [S, behaviour]
- Metadata text that starts or ends with a Unicode space around a number (U+2003 then `800`) can't be saved where the
  database's locale counts it in `\s`: the triggers' `NUMERIC_TEXT` matches, then `::numeric` refuses it, and the run or
  `POST /inputs` fails. `[ \t\n\r\f\v]` instead of `\s`, in a migration that replaces `input_metadata_add`. [S, bug]
- The triggers make inserting inputs with metadata ~5 times slower (10k inputs, `POST /inputs`' maximum: ~1-1.6 s);
  new keys and values are inserted in order, but two bulk inserts of the same new values still wait for each other.
  [S, perf]
- Keys whose values are all different (capture ids) are listed like others: 20 values of 1 input each. Mark them
  (`distinct` = `count`) and offer only the search. [S, UX]
- Cached facets (5 minutes) don't see a new run that shows an input the live filter hid (its counts), nor metadata
  changed by another project on a shared input. The live filter (`input_projects.hidden_runs`) is refreshed when runs
  are deleted, restored or removed through the ORM (`watch_live_runs`); SQL that sets `outputs.deleted` or deletes
  outputs without the ORM is seen within a minute (restores within an hour), and so are deletes in a process that
  doesn't reach Redis. Each process refreshes a project once per change: N processes, N refreshes. [S, behaviour]
- Inputs whose database is relative (`database: tests/data`, relative to the project's qaboard.yaml folder in the
  repository) have no viewer (the server reads absolute paths only), and as thumbnail the preview their runs sent
  (`backend/input_previews.py`); the web app says they're "in the
  repository", and `qa run` warns when the commit doesn't have the input as it is (`git.input_git_state`, the run's
  `data.input_git`, a tag in the viewer's runs). Left: their identity is (database, path) across every project, and
  across commits. Two repositories' `tests/data/a.png` are one input, with one metadata (global); one path is one input
  at every commit, whatever its content then, so runs compared across commits may have run on different files.
  Fix: servers with `inputs.shared_by: namespace` already keep them per repository (`test_inputs.scope`,
  `backend/input_scopes.py`); for the others, the job that splits the shared rows by the repositories that ran them
  (`docs/design/input-identity.md`, release 2), then drop the unique constraint on (database, path); and record the input's git blob id with each run (`git ls-files -s`, free) to tell when the
  content changed between two runs compared. `qa` doesn't check LFS files that weren't fetched. [M, behaviour]
- Previews that runs send of inputs the server doesn't read (`backend/input_previews.py`, `qaboard/input_previews.py`):
  only for files that Pillow or the site's thumbnail decoders read where the run is (the site package must be
  installed there; no hook for one project's own formats); a folder input's is its first image; audio, text and
  other files in a repository have nothing to open (the server never reads them; runs could upload small ones);
  kept in the thumbnails' cache, so the least recently shown are lost until their input runs again; never replaced
  when the file's content changes (one per project and input, until pruned); inputs added with `qa inputs add`
  have none before their first run. [M, behaviour]
- Path mappings (Linux paths to Windows shares, `QABOARD_PATH_MAPPINGS`, sent in `/api/v1/config`) are one list for the
  server. Fine when everyone shares one storage; a server whose namespaces mount different storages needs them per
  namespace or project, set by their admins, with the server's as the default
  (`docs/design/input-identity.md`). [M, behaviour]
- QA-Board expects inputs to exist where runs start: it doesn't know where a dataset comes from, and fetches
  nothing. Teams that download datasets before runs (into the checkout, a cache on the runner) script it around
  `qa`. A product gap more than a bug: decide with `docs/data-plan.md` what QA-Board should manage. [L, product]
- Inputs are never removed: `test_inputs` and `input_projects` rows stay when their runs are deleted, hard deletes
  too. Projects that generate inputs (a new file, a unique name per run) pile up inputs nobody can run again, hidden
  by the live filter (`input_projects.hidden_runs`): every query still reads their rows (500k hidden: ~35 ms more),
  and a full refresh (after runs are restored) looks them all up (~1.5 s). Prune `input_projects` rows whose runs are all gone (not those of
  collections). [M, perf]
- Metadata keys with a few other values (`"n/a"` among numbers) stay values to tick in the facets, without histogram (a
  range in the URL still filters their numbers): a histogram of a mixed key's numbers. [S, behaviour]
- Windows runs that send `a\b.png`, and UNC databases (`//server/share`), aren't normalized like `qa inputs add`
  does: the same file can be two inputs, and its folders are one name. [M, data]
- Missing files (`file_missing_since`, `backend/input_files.py`): only the thumbnails of inputs people scroll past and
  "Check files" mark them; nothing checks in the background, so a deleted folder nobody opens stays listed. A
  scheduled job per data folder would. The reachability rule (database and deepest existing folder not empty) can be
  fooled by a mount point that has a stray file, or by a nested mount whose parent has other folders and whose own
  mount point is gone: those files are marked missing, then cleared once found again. `qa batch` on a collection
  still tries the missing members and fails on each, instead of skipping them or refusing up front. The "file
  missing" date is when the server first saw it gone, not when it was deleted. [S, behaviour]

## Local changes (`data.local_changes`, `qa restore`, November 2026)
Design: `docs/rfcs/local-changes.md` ("Later" lists the features left out).

- Runs of a local `qa batch` that start more than 5 seconds after its capture (`FRESH_BATCH_SECONDS`) run `git status`
  again to check the batch's fingerprint: on a repository where status takes seconds, a 1000-run batch still pays
  it for most runs. A longer window would record the batch's patch for runs that started after an edit. [S, behaviour]
- A `qa run` whose first request to the server failed saves no patch: it only talks to the server again when it ends
  (heartbeats don't get the server's level). `start_run()` saves it once a later request gets through. [S, behaviour]
- With a storage shared with the server, `qa` writes the patches itself: `runs.local_changes` is followed by `qa`,
  not enforced. Only uploads are refused. [M, behaviour]

## Logging with W&B and MLflow code (`qaboard/integrations/`, November 2026)

`qaboard/integrations/wandb/` (drop-in, `mirror()`, `python -m`), `qaboard/integrations/mlflow/` (tracking store
plugin, `qaboard:` and `qaboard+<uri>`). What QA-Board lacks as a product is in the compatibility matrices of
`website/docs/from-wandb.mdx` and `from-mlflow.mdx`, and said at runtime through `_common.Unsupported`: keep the three
in sync. Limits of the shims themselves:

- Reading runs back through the trackers' APIs doesn't reach QA-Board: `wandb.Api()` is a no-op in the drop-in
  module, and MLflow's `search_runs` sees only the current process's runs (or the real store's, mirrored). Scripts read
  QA-Board's runs with `qaboard.runs(project=, experiment=)`. [M, behaviour]
- Both use private parts of `active_run.py`: `_summaries` (wandb's `define_metric` after the start), `_series.last_step`,
  `_default_input`, `_metric_value`, `_jsonable`, and install `start_run()`'s exit hooks early (a run first started at
  exit can't register atexit hooks). Make them public, or a small `ActiveRun.set_summary()`, before a third shim. [S, behaviour]
- Runs start lazily (at the first metric, log, artifact or end) so that the config or params set after `init` are
  part of the identity: *log.txt* misses what was printed before. [S, behaviour]
- MLflow: all params logged before the first metric become configurations (`QABOARD_MLFLOW_CONFIGS` narrows them):
  autolog's dozens of params make long configurations. Params are parsed back to numbers. [S, behaviour]
- MLflow has steps only: summaries and axes come from the environment (`QABOARD_MLFLOW_SUMMARY`, `QABOARD_MLFLOW_X`),
  for every run of the process, not per run or from the code (a tag like `qaboard.x` would be). A step's metrics are
  one `run.log()` only when they come in one batch (`log_metrics`, `log_batch`): an `epoch` logged by its own
  `log_metric()` after the values at that step is the next points' epoch. Lightning's `autolog(log_every_n_step=N)`
  logs epoch metrics at the epoch's index and step metrics at the global step: by step, their plots don't line up
  (`QABOARD_MLFLOW_X=epoch` only helps when the module logs `epoch` itself; not checked with Lightning). `log_metric(timestamp=)` is dropped: a
  point's time is when it's logged (`ActiveRun.log()` takes no time; `SeriesWriter.append` does). [S, behaviour]
- MLflow datasets (`log_input`) are parameters, `datasets/<context>/<name>` = digest and source type, never
  configurations: two runs on different data compare as the same test, with a changed parameter. [S, decide]
- MLflow standalone: reading runs or artifacts of other processes raises; `synchronous=False` is logged synchronously.
  Mirror: `get_tracking_uri()` and artifact URIs show the `qaboard+`/`qaboard-artifacts:` forms; a hand-written
  `mlflow-artifacts:/` URI doesn't resolve; no Databricks. Checked by hand against MLflow 3.18.0 (November 2026, the
  tests' fake QA-Board server): `qaboard:`, `qaboard+sqlite:`, `qaboard+file:` (MLflow 3 wants
  `MLFLOW_ALLOW_FILE_STORE=true` for any `file:` store) and `qaboard+http:` to a local `mlflow server`, with params,
  tags, metrics with steps, `log_text/dict/image/table/artifact`, `get_run()` and a failed run; the tests pass with it.
  `MirrorRegistry` was checked once, against an MLflow 3.18 server. [M, behaviour]
- Only Python clients: MLflow's R/Java/REST clients would need the server to accept MLflow's REST API
  (`docs/rfcs/python-sdk-runs-follow-ups.md` D). [L, decide]
- wandb: when wandb isn't installed, the runner puts the shim in `sys.modules['wandb']`: libraries that probe for
  wandb (Transformers' `report_to`) may think it's installed and reach submodules the shim lacks (warned no-ops).
  `WANDB_MODE=offline` keeps the QA-Board run local too. A bare `sys.exit(3)` after `mirror()` or the drop-in import
  ends the run as finished (with `python -m` or a `with` block it is failed). Tests use a fake wandb (`TestRunner` is
  skipped where wandb is installed). Checked by hand against wandb 0.31.2 (November 2026, `WANDB_MODE=offline`, the
  run made shared by the test script): `python -m` (exit codes, an exception), `mirror()`, `define_metric`, summary,
  artifacts, `alert`, and without wandb installed; again with wandb 0.31.3 (December 2026): `WANDB_MODE=offline`
  mirrored, `define_metric("val/*", step_metric="epoch", summary="max")`, `hidden=True`, images with boxes,
  histograms and tables per step. [S, behaviour]
- wandb: `define_metric(goal=...)` and `summary="best"` are kept for older wandb versions: wandb 0.31's
  `define_metric()` has no `goal` (a TypeError from wandb itself when mirrored). Goals are process-wide
  (`qaboard.metrics.define_metric`), given to each metric the run logs that matches, a name over patterns: a later
  run in the process with the same names gets them too. `hidden=True` is said, not kept: W&B hides the series from
  its automatic charts only, and keeps it in the summary, so it stays a metric here. [S, behaviour]

## Logged media (`qaboard/media.py`, `webapp/src/viewers/media/`, November 2026)

`run.log()` with `qaboard.Image/Audio/Video/Table/Histogram/Text/Html/Plotly/File`, `run.log_media()` and
`log_image/audio/video/table/histogram/text()`; the card's **Logged media**; the audio viewer. Format: the docstring
of `qaboard/media.py`, tested with the web app's parser on `tests/fixtures/media/`.

- Every logged item is a file, kept: nothing downsamples media like `series.json` does series. A training that logs
  a batch of images at every step fills the storage, and *media.jsonl* (read whole by the web app, histograms inline)
  grows: 1000 steps of 50 histograms of 64 bins is ~20 MB. Keep at most N steps per key in the web app's view, or
  thin out old steps. [M, behaviour]
- Files are written synchronously by `log_media()` (encoding included): a big batch of images slows the step it is
  logged at. A writer thread, like the series'. [S, behaviour]
- Boxes are kept simple, to be redesigned: one list per image, `group` and `label` as texts, no class ids or
  per-class colors and toggles. Masks aren't kept (wandb's `masks=` is said once). [M, decide]
- Videos from frames are GIFs, with Pillow: no MP4 encoding (it needs ffmpeg). [S, behaviour]
- MLflow: `log_image(key=, step=)` keeps one image per key and step (index 0, the last wins); `log_table` is a table at
  the run's last step, re-logged when MLflow appends to it; *.parquet* tables are only files. Tests write MLflow's
  files themselves (`key+step+N+timestamp+T+uuid.png`, `~` for `/`, and the 2.x `%` form): its `log_image` needs
  Pillow. Checked by hand with MLflow 3.18.0's own `log_image(key=, step=)` and `log_table`, standalone and mirrored.
  [S, behaviour]
- wandb: `wandb.plot.*` charts are logged as their tables, not drawn; `Object3D` and `Molecule` from data aren't
  kept; the real wandb's private attributes (`_path`, `_image`, `_boxes`, `_sample_rate`) are read: tests use a fake
  wandb. Checked by hand against wandb 0.31.2: images from arrays, files and Pillow with boxes (`minX`... and
  `middle`/`width`/`height`, pixels and fractions) and masks (said, not kept), audio and videos from data (wandb itself
  needs soundfile and moviepy for them), `Html`, `Plotly`, `Histogram`, a `Table` with image cells, `plot.line_series`.
  [S, behaviour]
- Only runs started from code log media: `qa run`'s `run()` has no `context.log_media()`. They can write
  *media.jsonl* themselves, but the card adds **Logged media** by itself only for runs with `data.sdk`: others list
  it in *qaboard.yaml* (`type: media`). [S, decide]
- `qaboard.runs(url)` runs have `series()`, not `media()`: reading another run's media needs its folder. [S, behaviour]
- *media.jsonl* has the times things were logged: bit-accuracy checks see differences, like with *series.jsonl*. [S, behaviour]
- While a run goes on, the uploader lists and stats all of *media/* every 10 seconds (only for runs with a
  *media.jsonl*): with 10^5 files on NFS, send the files the new lines of *media.jsonl* list instead. [S, behaviour]
- MLflow: in mirror mode, `mlflow/run_id` and `mlflow/url` differ in every run, so the card and the "vs. reference"
  callout show them as changed settings: params that describe a run rather than configure it need a place of their
  own (run metadata, or a prefix the params diff skips). [S, behaviour]
- Every series is a metric (its last value), the learning rate too: a cosine schedule's run shows `lr 0` in its
  metric chips. Default `summary="none"` for names like `lr`, or let shims mark them. [S, behaviour]
- The demo stack's runs log every key at the same steps as their reference: the "from step N" chips, reference-only
  keys and the timeline's separate rows never show in its screenshots. Seed one pair whose reference logs at other
  steps and one key only the reference has (`docs-media/demo/local-stack/project/train.py`). [S, no change]
- Maintenance, later: split `qaboard/media.py` into encoders (Image, Audio... with png/wav) and storage (MediaLog,
  read_media); `Table.encode()` raises while `MediaLog._prepare` special-cases tables (let tables encode their cell
  files); `Html`/`Text` tell paths from contents by heuristics (an explicit `path=`); `FullAudioViewer` (~330
  lines): extract its zoom window, region drag and shortcuts; `test_logging_media` is one 50-line script in a
  subprocess (split the warn-and-skip cases from the API's shape). [S, no change]
- The local stack (`docs-media/demo/local-stack/`) assumes Debian or Ubuntu as root (bind mount, `runuser`,
  `/usr/lib/postgresql`, `/mnt/qaboard`), and its ports and defaults are repeated in its scripts: a non-root path
  (`pg_ctl` on `PATH`, results under the stack folder) and one `stack.json` that `stack.py up` writes. [S, no change]
- Web app: the evolution strip and the contents' thumbnails are for images only. `f` takes the image viewer full
  screen only within the few seconds browsers allow after a key press: when the viewer takes longer to load, it stays
  where it opened. [S, behaviour]
- Web app: clicking a series plot to pick the media's step is checked in a browser only (Plotly doesn't run in
  jsdom): a Playwright check on the demo stack would keep it. The series' cursor uses the reference's media steps
  only when the series view gets the reference run (it has the series file too). [S, behaviour]
- Web app: the image viewer draws a set of regions over every image it shows, not per side: the new and reference
  runs' boxes are two sets ("Boxes of <name>"), one shown at a time. [S, behaviour]
- Web app: keys render lazily with placeholders sized from width and height, not a virtualized list; up to 40 images
  of the neighboring steps are prefetched. The audio viewer decodes and draws on the main thread (~2 s for 10 minutes
  of stereo 48 kHz): a worker. [S, behaviour]
- The step and the opened sample are in `?controls=` (`media_step`, `media_focus` with the run's id), not in
  `src/selection.js`: several cards on a page would collide on a page-level key or sample. [S, decide]
- Web app: without an image server, or when it can't read a file, the image viewer shows the file as the browser
  decodes it (PNG, JPEG, WebP, GIF, AVIF, BMP): no tiles (a big image loads whole), and region thumbnails, which are
  IIIF, stay empty. TIFFs and raw formats still need the server. [S, behaviour]

## Results sent over HTTP (`storage: upload`, `qa upload`, November 2026)
Design: `docs/design/ingest-upload-sdk.md`. Tested with unit tests and a fake server (`tests/test_upload*.py`,
`tests/test_active_run.py`, `backend/tests/test_uploads.py`), and end to end in CI's `docker` job
(`.github/scripts/uploads_e2e.py`: `qa upload`, `start_run()` and `qa run` with `QA_STORAGE=upload` against
`docker-compose.yml`'s defaults, through nginx and the image server, `qa check-bit-accuracy` against an uploaded
reference, a killed run failed by the heartbeats, batches started from the web app); **not** on Windows, nor on any
object storage mount.

- `qa upload` keeps a copy of what it sends in the project's (or the current folder's) *output/*, like any shared
  run: CI workspaces don't mind, laptops may. [S, behaviour]
- Left by the security reviews of the endpoints that write files (first three in `backend-admin/uploads.mdx`):
  - uploaded HTML, SVG and XML run as the people who open them where admins turn `QABOARD_SANDBOX_HTML` off. `/s/`
    sends `nosniff` [S, behaviour];
  - with `QABOARD_TUNING_RUNNER=local` or `celery` (opt-in, warned about in Admin → Settings), anyone who can send a
    project's artifacts or start its batches runs code as the backend's account and reads its files (only the
    environment is scrubbed) [M, behaviour];
  - no limit on the number of files or a project's bytes (inodes, quotas), and the free-space check isn't atomic
    with concurrent uploads [M];
  - the tokens of batches started before their limits (`tokens.run_allowed`, `output_dir_allowed`, December 2026)
    still change any run of their batch, saved anywhere under the storage roots, until they expire (a day unused, 30
    days at most) [S];
  - in the chart, the backend's NetworkPolicy (`backend.networkPolicy`) keeps other pods from its uwsgi port only
    where the network plugin enforces NetworkPolicies (CI renders it; nothing checks it is enforced); ingress
    controllers other than ingress-nginx (whose request buffering the chart turns off) may buffer bodies before nginx
    checks tokens [S];
  - commit ids aren't normalised: `CiCommit.get_or_create` looks them up case-sensitively and by prefix, so an
    upper-case or short id from a project token creates another commit (batch tokens need the exact full id, and
    never create commits or projects). Lowercasing for everyone would move shared-storage folders, which both the
    server and `qa` derive from the id as given, and orphan existing upper-case rows [S, behaviour];
  - a SIGKILL (or uWSGI's harakiri) during a write leaves a `.qaboard-upload-*` file next to it: not served, and
    removed by the jobs worker after a day (only when it runs). [S]
  - files show as they arrive, and a run started again while its previous attempt still sends gets the old
    attempt's late files (`ingest-upload-sdk.md` §3 item 6) [S-M];
  - uploads share uWSGI's threads with the web app, with no limit per token (§3 item 4) [M].
- Files a run removed after they were sent (`outputs.live`) stay on the server. [S, behaviour]
- A run killed without a chance to say so (SIGKILL, a lost machine) is failed after
  `QABOARD_SILENT_RUN_TIMEOUT_MINUTES` (`backend/backend/heartbeats.py`), with the files it sent: only runs from
  clients that send heartbeats, and only when the jobs worker runs. Its files are not cleaned. A run the server
  never heard of isn't sent later. [S, behaviour]
- No quotas per project, no deduplication (a bit-accurate rerun sends everything again), no resume inside a file:
  files over `QABOARD_UPLOAD_MAX_FILE_MB` are refused. [L]
- `qa batch` with cluster runners only works when the nodes share the working directory with the machine that
  starts the batch, or on Kubernetes with an image per commit. Runs started from the web app (tuning, redo) run from
  the artifacts `qa save-artifacts` sent, with a token per batch, on Kubernetes or, when admins opt in, the server's machine only: not
  with the LSF or Celery runners. Tokens are revoked when the batch is stopped and expire 10 minutes after its last
  run ends, except `qa optimize`'s and redo's: they expire a day after their runs stop. On Kubernetes, the driver
  pod gets the batch's files in its ConfigMap (768 KiB at most) and sends its log with the token: what it prints
  after the token expired, that the server refused, beyond 4 MiB while the server is slow, or after 60 s at the end
  is only in the pod's logs (the log's first line says how to read them) [S]; `qa optimize` can't resume an experiment
  started again (its journal stays in the pod). See `docs/design/ingest-upload-sdk.md` §1 and §3 item 13. `qa check-bit-accuracy`
  compares fetched manifests only, not files (`QA_BITACCURACY_CMP`); `qa optimize` keeps its journal on the machine
  that runs it. `qaboard.runs(url)` gives uploaded runs' `output_dir` on the server, not a local folder. [L]
- Storage locations (`backend/backend/locations.py`, Admin → Storage) are folders the admin mounts inside
  `QABOARD_STORAGE_ROOTS`: no credentials, no native object storage access. Runs in a location store its URL:
  storage usage per folder skips them, and scans by project don't look in locations (a scan of the storage roots
  recognizes their runs). Clients can't yet write to a location directly (a cluster that mounts the bucket still
  uploads). [M]
- For a project with `storage: upload`, the folders the server derives from storage settings (a commit's or a
  batch's folder, `Project.storage_roots`) are under the upload root, with the shared storage's layout: nothing is
  there. Runs' own folders are always the ones saved with them (`output_dir_override`). [S, no change]
- `examples/software-quality/qa/junit.py` and `qaboard/junit.py` read reports the same way, twice: the example is
  meant to be copied. [S, no change]
- `/s/` and `/iiif/` check who asks in the default nginx configuration and the chart (`snippets/qaboard-files-auth.conf`,
  `qaboard-iiif-auth.conf`, `proxy.restrictFiles`), not in sites' own configurations that leave the snippets out, nor
  on image servers hosted elsewhere (`QABOARD_IMAGE_SERVERS`, e.g. SIRC's). nginx keeps the backend's answer for an
  image a minute per image and credentials: access removed takes up to a minute to apply to images. [S]
- **`run.local_path()` (`qaboard/run_files.py`)**: downloads are checked for their size only (the size the server announced, and not shorter than
  the run's manifest lists: its hashes are of text files with normalized line ends, and MD5); two processes that ask for the same file at once fetch it once (a lock file; where the
  cache's filesystem has no locks, each downloads it); a cut download starts over; the cache's eviction can remove a file another process was just given
  (it sorts by when files were last asked for, so only under a limit smaller than what is in use); folders need the
  run's manifest (files the manifest skips, like *log.txt*, are only fetched by name); commits' artifacts aren't
  covered.

## Buckets projects bring (`backend/buckets.py`, November 2026)
Design and the list of what is left: `docs/design/bring-your-own-bucket.md` §5. Known when it shipped:
- **Tested on moto only** (in the tests, and through the real nginx configuration by hand): never on AWS, R2, MinIO
  or Ceph. What moto doesn't check is what real storages do: signatures, the signed `Content-Length` and
  `x-amz-checksum-sha256` being enforced, role assumption (`sts:AssumeRole` with an external id), virtual-host
  addressing, and `Range` on HEAD. Try each provider before telling its users it works.
- **The image server reads buckets only with `QABOARD_IMAGE_SERVER_SECRET`** (`services/cantaloupe/delegates.rb`,
  `backend/image_server.py`; the chart generates it, compose sites set it in `.env`). Without it, or when the image
  server can't reach the bucket, the viewer falls back to the file's URL: PNG, JPEG and WebP show (when the TIFF
  next to a PNG was asked for, the PNG: `run_image_urls`), TIFF and huge images don't. What was run, December 2026:
  Cantaloupe 5.0.8 (the release zip, the logback patch, Java 21) with our `cantaloupe.properties` (storage prefix,
  caches and logs moved), the dev server with a project's bucket on `moto_server` behind a relay that logged each
  request, and the real nginx configuration (`services/nginx`, rewritten for local ports) in front of the backend
  under uwsgi. info.json and regions of a PNG, a non-ASCII-named PNG, two TIFFs and an 8000x6000 LZW TIFF from the
  bucket, compared with the sources by pixel (regions identical; downscaled views within 0.2 of a level), a local
  image, a missing one (404); through nginx with the project private: 401 anonymous, 403 non-member, 200 member. The
  bucket only saw requests signed for their method, never an `Authorization` header; the secret and the bucket's
  signed URLs never appear in Cantaloupe's logs (its level is `all`). No secret, a short one, another one, an
  unreachable backend: bucket images 404/403/500, local ones unaffected. Not run: the Docker image, compose, the
  chart (no Docker daemon or helm here), real S3/R2/MinIO, image servers other than ours (raw formats at some sites).
- **A delegate script that doesn't load breaks every image** (Cantaloupe answers 500, it has no fallback):
  `tests/test_cantaloupe_config.py` runs it with `ruby` (skipped without ruby) and the image copies it where the
  properties say. Sites that mount their own `cantaloupe.properties` keep the filesystem only.
- **Bucket images cost a backend request per 2 MB read** by Cantaloupe (HEAD, then ranged GETs, each redirected):
  ~75 for the full view of an 83 MB TIFF (5 s on moto), and ~2.5 ms more per uncached tile of a local image for the
  delegate. Tiles are then cached 5 days by path, like local ones: a run that starts again shows its previous
  tiles until they expire (as for the server's files; nothing purges Cantaloupe's cache).
- **Cantaloupe follows any redirect the bucket's endpoint sends** after the backend's 302 (5.0.8 builds HttpSource's
  OkHttp client with `followRedirects(true)`, with no setting to turn it off), and resolves hosts itself. It is only
  sent to Amazon S3 and endpoints admins listed in `QABOARD_BUCKET_ENDPOINTS`, which they trust; buckets on endpoints
  `*` allows are read by the backend for it (`api/files.py` `relay_object`), so their tiles' bytes cross the backend.
- **Missing bucket files** under a run's folder: the backend redirects anyway (it doesn't ask the bucket first),
  the bucket answers 404 (or 403 for credentials without `s3:ListBucket`), and Cantaloupe says the same.
- **The server still stores** the logs and series of runs in progress, every run's manifests, `metrics.json` and
  `run.json`, and commits' artifacts unless a bucket is for them. Finished runs' other files move to their bucket
  (`backend/bucket_moves.py`, December 2026). Its limits: the backoff of runs whose bucket doesn't answer is in the
  worker's memory (a restarted worker tries them all again at once); the move runs only in the
  jobs worker (a server without one keeps the logs); a server reader that opened a file's path just before it
  moved (`readable_file`) can fail once; files under `QABOARD_INLINE_MAX` stay; a run that continues
  (`--keep-previous`) shows the bucket's older log until it sends its own again, whole (clients never append to a
  log the server moved). Runs it can never move are given up, in `data.files_moved.skipped`: `no_bucket` (tried
  again when a bucket is connected for their URL), `cant_remove` (a file the server can't open, lock or remove,
  e.g. a read-only folder: tried again only if the run continues; clear `files_moved` to try again by hand). Runs
  whose folder isn't an uploads run folder (`_snapshot` returns None) are still asked about at each pass, with a
  backoff. Not tried on real S3, R2 or MinIO.
- **Named series** (`<name>.series.jsonl` and `.series.json`, `qaboard/series.py`) aren't sent while uploaded runs go
  on, but for `system.series.json`: only `series.jsonl`, `media.jsonl`, `log.txt`, `series.json`, `run.json` and
  `media/` are (`qaboard/upload.py` `APPENDED_FILES`, `LIVE_FILES`), and what `outputs.live` lists. At the end they go
  to the bucket like any file. QA-Board writes no other named series; projects may.
- **Hard deletes before December 2026 left bucket files**: soft deletes with `ignore` kept some objects, and
  `hard_delete` never deleted in buckets. It does now (`jobs/hard_delete.py`), for the runs it deletes from then on.
- **Exports download bucket files in the web request**: at most `QABOARD_EXPORT_DOWNLOAD_MAX_MB` (2 GB) per export,
  and files not downloaded after 200 s are left (`TooSlow` in the report), since harakiri and nginx stop requests
  after 300 s; one stream per file, one file at a time; an export again into its folder downloads everything again.
  A background export would lift it (`bring-your-own-bucket.md` §5 item 6). Runs with over 100,000 objects under the
  pattern's prefix: the rest isn't considered (a note says so). moto doesn't check signatures: the tests don't show
  that the URL given to the user's process reads only its file.
- **Zip exports are sent in the web request too** (`send_zip` in `api/export_zip.py`): files left after 210 s
  (`ZIP_DEADLINE`, checked before each file and each 256 KB) are `TooSlow` in `0.export-errors.txt`; an entry that
  fails midway (a bucket that stops answering, the deadline) is dropped from the zip's directory, its bytes stay in
  the file. Each zip holds a uWSGI thread for up to ~4-5 minutes (a slow client too): the chart's default, 1 process
  × 4 threads, serves everyone else with what's left; a few people downloading big zips at once slow the whole
  server. Zips aren't Export records: Storage usage and the folder ids don't list them. Zips over
  `storage.export_link_from_mb` (200 MB) are prepared by the `export` job instead (`backend/export_jobs.py`), which
  has no deadline: below it, the request's limits stay.
- **Zips prepared by the `export` job are downloaded through Flask** (`send_file` in `api/exports.py`): uWSGI's
  offload threads (`offload-threads` in `backend/uwsgi.ini`) send them, so harakiri (300 s) doesn't cut slow
  downloads (checked with uWSGI alone: a 20 MB file at 2 MB/s with harakiri at 3 s). Not checked behind nginx with a
  slow client and a zip over nginx's 1 GB of temporary file, where nginx stops reading from uWSGI for a while. Range
  requests (resuming a download) aren't offloaded. nginx's `X-Accel-Redirect` to an internal location on the
  archives folder would take uWSGI out of it; not done, since that folder can be anywhere in the storage. Archives
  aren't counted in storage quotas (like folder exports, `storage-quotas.md` §6), and the storage scan sees
  `.archives/` as files QA-Board doesn't track, owned by the server. A job interrupted by a deploy starts its zip
  again from the beginning. There's no notification in the app: the email, the dialog and Storage usage say it.
- **Exports to a project's bucket** (`api/export_bucket.py`): archives (zips by link) stay on the server even when the
  project has a bucket for exports; writing them there with a signed download URL isn't done. Files of other buckets
  stream through the server (download, then upload in parts, 2 parts of 64 MiB in memory at a time) when the
  credentials for exports aren't the runs' (`same_storage` compares the endpoint and the access key or role, then
  tries CopyObject and falls back); no size cap, no deadline. Progress is saved per file, not within a big file.
  Deleting an export while its job writes it can leave the files written after the deletion (the job stops at its next
  tick). Not counted in storage quotas, nor in the bucket's usage QA-Board shows. A refused upload of the report
  fails the export when its files were written (`0.export.csv` is missing).
- **Exports agents write** (`backend/export_agents.py`, `qaboard/export_agent.py`, December 2026): one file at a time,
  each through the server (bucket files straight from the bucket; crops are made on the server, which downloads
  bucket images for them). Not resumed: an agent killed mid-export leaves its partial folder (Ctrl+C removes it) and
  the export fails 5 minutes later. Deleting one only forgets it: its files stay on the agent's machine, and nothing
  cleans them up. The file endpoint serves any file of the export's runs, as who asked, not only planned ones (it
  plans nothing, to stay cheap per file); the report's files are planned again, and say when the names changed
  meanwhile. Windows' path length is checked against the folder's name only: the agent's FOLDER isn't known to the
  server. Files are written as the agent's account, with its umask: people read them if its folder lets them.
  Agents only offer the folders they advertise in the projects their token covers; a folder name (`NAME`) is shown
  to people as it is.
- **The storage scan reads `Output.output_dir`**: it doesn't see bucket files. Storage usage counts `data.storage`
  (the client's measure of all files) and doesn't split what the server holds from what the bucket holds.
- **The server's readers download whole files** from the bucket into a cache (`bucket_files.local_copy`) for pixel
  values and differences: slow the first time for huge images. Files above `QABOARD_BUCKET_CACHE_MAX_FILE_MB` (1 GB)
  are refused (413); one download per file at a time.
- **`*` in `QABOARD_BUCKET_ENDPOINTS`**: the server checks the address of each connection (`buckets.address_checks`),
  and gives nginx the address it checked. Left: through an HTTP proxy (`HTTPS_PROXY`), the proxy resolves the host,
  and only the connection to the proxy is checked (the proxy's own rules apply, as for webhooks); nginx gets the
  host's first address only, with no fallback when it doesn't answer; each file read through nginx costs the backend
  a DNS lookup. Batches the server starts (`QABOARD_TUNING_RUNNER`) fetch commits' artifacts with signed URLs and no
  check, like any code of the project they run.
- **Buckets' certificates** (December 2026): nginx verifies them (`snippets/qaboard-bucket-tls.conf`, written by
  `services/nginx/bucket-cas.sh` from the image's CAs and `QABOARD_BUCKET_CA_FILE`), and the backend with the same
  (`buckets.ca_bundle`). Left: a server that runs nginx without `configure.sh` keeps the checked-in snippet, which
  reads no bucket (502); Cantaloupe trusts only the CAs of its build (`cert/`, `CA_CERT_URL`), not
  `QABOARD_BUCKET_CA_FILE`; batches the server starts download commits' artifacts with `qa`'s own CAs; the backend's
  bundle is written once per process to a temporary file, so a changed `QABOARD_BUCKET_CA_FILE` needs a restart (as
  nginx does). Not run in docker compose or the chart: tested with nginx and a TLS server in `tests/`.
- **nginx's error log has signed URLs**: when a bucket fails (a refused certificate, a timeout, a reset), nginx logs
  `upstream: "https://...?X-Amz-Signature=..."` at level `error`. The URL reads one file for 15 minutes; whoever reads
  the proxy's logs reads it. Not fixed: hiding it would hide why buckets fail (`error_log ... crit` in the location).
- **Every 404 under `/s/` now asks the backend** (it answers without a query when no bucket exists), and bucket
  files ask it for every read: nothing is cached in nginx. nginx no longer logs missing files (`log_not_found off`).
- **A run that starts again while its previous attempt still sends** can leave that attempt's objects in the
  bucket, like files on the server (`ingest-upload-sdk.md` §3 item 6). With `delete: false`, restarted runs always
  leave their previous objects: names that the new attempt doesn't rewrite still show in the file browser.
- **Measuring a run's objects when it ends** is the jobs worker's, after the move: `data.storage_bucket` is unset
  until it ran (without a worker, never). Removing a restarted run's previous objects is still in the request that
  starts it (`clean_bucket_files`: a listing and deletes of the run's prefix): a slow or unreachable bucket slows the
  start of restarted runs.
- **Old clients' big files** cross the server and hold one of its threads during the copy to the bucket.
- **Files sent in parts were tested on moto only**, which proves less than for single PUTs: it doesn't check
  presigned signatures, so not that S3 enforces the `Content-Length` signed into each part's URL; it completes an
  upload id whatever key the request names (the server's `parts_token` makes that moot for us, not for the claim
  that S3 refuses it); its ETags are the parts' MD5, like S3's without SSE-KMS (with SSE-KMS or on other storages
  they aren't, which is fine: we only pass them back); its minimum part size (5 MiB but the last) was lowered in the
  tests. Not checked anywhere: R2's "all parts but the last the same size" (we do), MinIO/Ceph/Garage's limits,
  whether a proxy or CORS setting hides the `ETag` header from `qa` (it then fails each file with a clear message),
  S3's answer to a `CompleteMultipartUpload` retried after a lost answer (we'd answer 422 and send the file again),
  and whether `s3:prefix` is a condition key of `ListBucketMultipartUploads` (the policy assumes not, and lists the
  bucket's uploads in progress without a folder condition).
- **The SHA-256 of files sent in parts isn't checked by the storage** (S3 has none for multipart objects): only the
  parts' sizes and the object's size. A file changed while sent is sent again by the next sync, but a corruption the
  same size would only show when someone compares with the manifest's hash.
- **Files in parts are sent one at a time** (their parts 4 at once): a run with many files over 100 MiB doesn't
  overlap them. No resume across process restarts: a run that dies mid-file starts that file again.
- **No metric and no background re-test**: a key that stops working shows when runs fail, or when an owner clicks Test.
- **Commits' artifacts in a bucket** (December 2026):
  - The server keeps what it reads (qaboard.yaml, manifests, the files `inputs.batches` matches, the entrypoint),
    decided from the commit's qaboard.yaml when each file is sent. A batch file added to `inputs.batches` later
    (the project's qaboard.yaml used for a commit without one) may be in the bucket: Run Tests says it's missing.
  - Listing the tests of a project with its own `iter_inputs`, on servers that run projects' code, runs in the
    server's copy of the artifacts, which lacks the bucket's files: imports of code in the bucket fail there.
  - `GET .../artifacts` and `CiCommit.artifacts_status` list the commit's prefix in the bucket each time (one request
    per 1000 files): a slow bucket slows the Run Tests form and the listing.
  - The cache of files by SHA-256 (`$QABOARD_ARTIFACTS_FILES`) is never cleaned by QA-Board, and batches copy from it
    (no hardlinks or reflinks): large builds cost a local copy per batch.
  - A bucket for both runs and artifacts has one `delete` flag and one largest file for both.
  - Signed download URLs last an hour: a batch whose downloads take longer fails on the last files, and is started again.
  - The server's copy of a file and the bucket's: the listing serves the server's unless its size differs from the
    manifest's while the bucket's matches; the server's older copy is removed when the manifest that lists the
    bucket's is sent. An older copy of the same size that couldn't be removed is served, and fails pods' SHA-256 check.
- **The chart and docker compose weren't run** with these changes: the proxy's `resolver` comes from the pod's or
  container's `/etc/resolv.conf` (`configure.sh`, into `snippets/qaboard-resolver.conf`); check `helm-e2e` and the
  compose smoke tests. `nginx -t` passed on the configurations `configure.sh` generates for the default, the sites',
  the example's and the chart's rendered conf (December 2026).
- **A server that includes `snippets/qaboard-files.conf` without `qaboard-files-server.conf`** passes `nginx -t`,
  then answers 500 for every missing file: nginx can't make the `error_page` depend on the other snippet.
  `tests/test_nginx_snippets.py` checks the repository's configurations; sites with their own must include both.

## Inputs in buckets (`backend/bucket_inputs.py`, `qaboard/bucket_inputs.py`, December 2026)
Design: `docs/design/bucket-inputs.md`. Checked end to end against moto (integration tests, and a `qa batch` on the
dev server); never against a real cloud bucket, nginx or Cantaloupe.

- **The cache trusts sizes and modification times** (not ETags: multipart ETags aren't hashes); with servers that
  don't send `modified`, sizes only. Files removed from a folder input stay in the cache. Nothing evicts the cache.
  Downloads are locked per file with `flock` (`.locks/` in the cache): none on Windows, and none on shared disks
  whose file system ignores locks (some NFSv3 setups): runs then each download, and the atomic rename keeps it safe.
- **`qa run` asks the server each time**, also for a cached input: no offline runs without a mount. Signed URLs
  live an hour: a folder input whose downloads queue longer than that fails (5,000 files at most anyway).
- **Filters that read files at batch time**: a custom `metadata()` used by `only`/`exclude` downloads every input
  the batch lists first (`iterators.filter_metadata`), one at a time, where `qa batch` runs. Entrypoints' own
  `iter_inputs` get paths of the cache that aren't downloaded yet: documented as not stable. Mounts work.
- `Run.input_path` (SDK, `qaboard.runs()`) is the cache or mount path, whether or not the file is there.
  `start_run(database="s3://...")` fetches its input, but only says so when the download fails: the run goes on.
- **Thumbnails**: the server HEADs the object (a request to the bucket per thumbnail, also for a 304), and copies
  the file only to make a thumbnail it doesn't have. Files above `QABOARD_BUCKET_CACHE_MAX_FILE_MB` have no thumbnail,
  and runs aren't asked for a preview of inputs in connected buckets (`input_previews.server_reads` doesn't check
  the bucket: a request per run that starts). In the Inputs grid, a bucket that fails shows the preview a run sent,
  if any, without saying so (the opened input says it: `not_read`).
- **Annotation sources and regions** take absolute paths (`api/annotations.py`): none on inputs in buckets.
- **Agents**: the "Run tests" form still says `unlisted` with agents, though the server could list a bucket's
  inputs itself. Redone runs are allowed when the commit's `inputs.database` (or `--databases`) covers their URL.
- **A bucket name is one storage per server** for inputs: the first scope to connect a name keeps it, which on a
  multi-tenant server lets a tenant squat a name (admins disconnect it). `s3://` only: no `gs://`, `az://`.
- **The image server** asks for files without a user: any connected bucket that reaches the file signs
  (`for_any_reader`). Mitigated by requiring a readable file to connect; credentials that read only part of their
  folder remain (design doc, residual risks). Tiles need `QABOARD_IMAGE_SERVER_SECRET`, like runs' files in buckets,
  and the connection test doesn't check it.
- **Public projects**: anyone gets listings (100k keys) and hour-long signed URLs (5,000 a request) of the connected
  folder, outside nginx's limits and unaudited (reads).
- **nginx with one `/s/<folder>/` location per folder** (older sites) has none for `/s/qaboard-bucket-inputs/`.
- `outputs.output_dir_uses_database` names the folder after the bucket and key: runs made before on a mount named
  by its path land elsewhere.
- Matching existing runs (`qa batch` skip, `assert-exists`) compares URLs: runs recorded with a mounted path before
  the project switched to a URL don't match.

## Storage quotas (`backend/quotas.py`, December 2026)
Design and what isn't there: `docs/design/storage-quotas.md` §6. Known when it shipped:
- The roadmap calls storage quotas experimental, but their docs pages and release notes don't. Decide which is
  right. [S, docs]
- **Only tested on moto and the dev server**: never with several uWSGI processes under load. Processes share what
  they admit every 2 s and cache usage 60 s: the overshoot under many parallel runs wasn't measured. [M]
- **Shared-storage runs are never refused**: they don't ask the server. Sites that only use a shared storage get
  the views and the requests, not the enforcement.
- **Commits' artifacts aren't counted** (`quotas.admit` gets no run to attach their size to), only refused when the
  project is already full. Keeping a size per commit would fix it. [S]
- **Runs on the server's storage count at least what they were allowed to send** (`storage_received`, design §3):
  a file sent twice (overwritten, or sent again after the connection dropped mid-file) counts twice until the run
  starts again or some of its files are deleted. Measuring the run's folder when it ends would be exact, at the cost
  of a walk of its files. [S]
- **Runs in their project's own bucket count the size they say until the server measured the bucket**
  (`data.storage_bucket`, after their files moved): a client can under-report for that time. The files the server
  keeps for them count as what they say minus the bucket's. [S]
- **What a process admitted is written at its next admission or usage read** (at most every 2 s): a process that
  admits one file then gets no more requests keeps it to itself, and the usage refresh counts it later. [S]
- **A run whose folder changed when it started again** (its project's new runs go to another storage location)
  leaves its previous attempt's files in the old folder, uncounted: the server only empties the new one. [S]
- **Storage usage now groups runs by the sender's account** (`storage_usage.RUN_USER`): runs sent with a shared CI
  token all belong to that account, where they used to show under the name `qa` claimed. Rows change at the next
  rebuild of `storage_usage`, not at the upgrade.
- **Usage by group reads `storage_usage` with `LIKE 'team/%'`**: no index serves it. It is cached a minute per
  process and only runs when a group has a limit; on a table of millions of rows, measure it. [S]
- **Emails when a quota fills** (`backend/quota_alerts.py`) are sent after the storage usage job only (not when a
  running run fills it), for the 500 biggest projects and people, not for members' quotas, and to the users who
  own a project (groups with the owner role aren't expanded). No Prometheus metric. [S]
- **Cost estimates are one price times bytes**: storage classes, lifecycle and egress are ignored; list prices in the
  bucket form's hint (S3, R2) are typed in the code and will age.

## Runners (Kubernetes, Dask on any scheduler, `qa doctor`, November 2026)
- **Agents** (`qa agent run`, steps 1 of `docs/design/batch-agents.md`): the web app's Run Tests form starts their
  batches with batch names people type (the server has neither the commit's batch files nor its inputs: no list of
  batches, no count of tests, and a typo is only found by the agent, whose refusal is in the request, not on the
  form); "Start from a previous batch" and "Run again" may offer batches kept in QA-Board that agents refuse;
  an agent runs `--jobs` requests at a time (4) as one account on one machine, with nothing between them but their
  folders; batches kept in QA-Board run on agents unless `--commit-batches-only` (no allowlist of their keys: a batch chooses
  its runner and its database); the form lists them for agents but not the commit's own (typed), and doesn't let
  people edit them there; the commit's artifacts are added to the agent's working copy from the server (also from
  a storage it shares: `?shared=1`, where a manifest without SHA-256 makes the server hash every file at each
  listing), never over tracked files, without removing files a later save dropped, and a failed fetch only shows in
  the batch's log; redo trusts the server for which inputs (under the commit's `inputs.database`, `--databases`) and
  doesn't know batches' own databases; a request given back by every agent that is online fails, even if another one
  starts later; a commit the agent already has on an allowed branch isn't fetched again, so a branch rewritten on
  the remote is seen at the next fetch; batches on a commit share its working copy (`builds/`, built once): two that write the same files there at once
  aren't kept apart, a build that depends on the first requester's environment is everyone's, and a commit's
  working copy keeps its runs' files until it is evicted (`--keep-builds`); claims scan every service token (`agent_tokens`); an automated tuning's search (its journal) is sent to the server
  with the agent's reports (`batch_requests.journal`, at most 2 MB: a bigger one stays on its agent, and is lost to
  the others) and its copies in `<workdir>/optimize/` are never removed; two requests of the same tuning at once
  write the same journal; stopping a batch ends its request, and the agent interrupts `qa batch` at its next report
  (10 s): runs that a scheduler already started only stop if `qa batch` stops them on Ctrl+C; the driver's log is the
  end of its output (64 KB, `batch_requests.log`, sent with each report), not the whole file; the tuning form doesn't list a batch's inputs. The Access page lists a project's agents (`webapp/src/access/Agents.jsx`), not a folder's or the server's. Agents are found by scanning service accounts'
  tokens (fine for tens). Folders' agents are created with the API. Windows wasn't tried. On servers that run batches too, a batch sent to an agent (`run_on`) can't use the CI workflow by name, and "Start from a previous batch" doesn't remember who ran it. `--run-as-command` was tried with a stand-in command only, never with sudo or a scheduler's bridge: the working copy's permissions for other users, `agent.setup` running as the agent, and stopping a batch that runs as someone else (signals) are untested. [M]
- **Batches run by a CI job** (`backend/agent_dispatch.py`): GitHub Actions and GitLab CI (no Jenkins); a GitLab trigger token is only checked by the first batch, and the
  docs' .gitlab-ci.yml (its `--clone-url` with the job's token) was never run;
  a folder's workflow is set with the API (the Access page sets a project's); one job per batch, started only when no agent is online, even when the
  one online can't take the project's repository or is busy for hours; we don't follow the job (its run isn't
  linked from the batch: GitHub's dispatch doesn't say which run it started), so a job that fails before asking
  shows as "waiting" until the request expires (15 min); the project's GitHub token isn't checked again after it is
  saved (expired tokens are found at the next batch). Tried against a fake GitHub and a fake GitLab only. [M]

Design and follow-ups: [docs/design/kubernetes-runner.md](docs/design/kubernetes-runner.md). Security boundaries are
documented for admins in `website/docs/backend-admin/runners.mdx`: we rely on the cluster's own tools (namespaces,
Pod Security, admission policies, Kueue/ResourceQuota) rather than re-implementing them.

### What was verified, what wasn't
- Real: the Kubernetes runner on a kind cluster (`.github/scripts/kubernetes_runner_e2e.py`, CI job
  `kubernetes-runner-e2e`), Dask with `cluster.type: local`, a real Celery worker for stopping batches
  (`tests/test_celery_stop.py`), backend integration tests on Postgres for stop/tuning/redo. The server starting and
  stopping batches on kind, installed with the Helm chart, for a project without a shared storage
  (`.github/scripts/helm_e2e.py --kubernetes`, CI job `helm-e2e`).
- Only with fakes/mocks: LSF, Slurm, PBS, SGE, HTCondor, OAR and Moab commands (submit, cancel), Jenkins, Dask on
  Kubernetes (`KubeCluster`), the server starting batches on a cluster with a shared storage. Try them on a real cluster before
  advertising them. `run_as: user` with a non-root UID first runs for real in CI. [M, no change]

### Kubernetes
- **A namespace is a trust domain** for batches started from the web app: the driver pod runs the project's code with
  a ServiceAccount that can create Jobs, so users who start batches in a namespace can act as each other (documented;
  `QABOARD_KUBERNETES_RUN_AS=<uid>:<gid>` runs them all as one account). Real per-user isolation: the backend creates
  the run Jobs itself, the driver calls back with a per-batch credential (design doc, "Follow-ups"). [L, API]
- Without a shared filesystem, `qa batch` needs an image per commit (`{commit}` in `image`, with `workdir`) and
  `storage: upload`; inputs still come from mounts or the user's code. Batches started from the web app still need
  a shared storage, or the artifacts `qa save-artifacts` sent: the pods download them, once per pod. Images per commit are looked up in their registry with pull
  secrets or `docker login` only (no credential helpers, no cloud IAM: ECR/GCR/ACR without a pull secret read as
  "can't tell"), once, without waiting for a CI that is still pushing; `--prefix-outputs-path` isn't mapped to
  `workdir`. [M, API]
- Secrets aren't forwarded to pods (they'd be stored in ConfigMaps), except the token of a batch QA-Board started
  (`is_batch_token`, `qaboard/runners/env.py`): runs of a `qa batch` from CI or a terminal that send results to a
  server that requires a token need a Secret through `job_template` (`env.valueFrom.secretKeyRef`) or a shared HOME
  after `qa auth login`. An `env_from_secret` option would be simpler. [S, API]
- *run-N.sh* forwards SIGTERM to the run through the script's process group, which it leads as the pod's PID 1:
  run by hand from a process that doesn't make it a group leader, only `timeout`'s runs get the signal, and
  the script waits for the others until SIGKILL. A command that ends in the background (`qa run ... &`) isn't
  waited for. [S, behaviour]
- `test_stopped_with_timeout_exiting_124` (tests/test_runner_kubernetes.py) hung once in CI (Ubuntu 26.04, uutils'
  `timeout`, bash): the pod's script still ran 10s after SIGTERM. Not reproduced in ~6400 stops under load, also with
  that `timeout` and bash 5.3. The test now lists the processes left: if it comes back, find out whether the script
  or the test's fake `timeout` missed the signal. [S, unknown]
- One namespace and kubeconfig context per batch: runs whose input type sets another one get a warning and use the
  batch's. When a group needs several Jobs (different pod specs, or too many runs for one ConfigMap), `concurrency`
  applies to each Job (with a warning). [M, behaviour]
- Kubernetes ≥ 1.29 only (per-index retries, `backoffLimitPerIndex`): older clusters are refused, by `qa doctor` and
  when a Job loses the field. [S, no change]
- Image pulls that keep failing for a pod fail the batch after 5 minutes, unless pods of its Job run or ran (a node's
  problem); waiting in a Kueue queue is never fatal. A fatal problem deletes all the batch's Jobs, also the groups
  whose pods run fine: the batch fails as a whole, like with Ctrl-C. [S, behaviour]
- The per-run `timeout` needs GNU coreutils' `timeout` in the image (BusyBox's is refused: it signals only its child):
  no portable fallback (killing `qa run` and what it started needs a process group). `qa doctor --test-job` checks
  it, and runs fail saying so. [S, behaviour]
- Why pods are pending is in the runs' `log.pending.txt` (and `log.pending.txt` next to a detached job's `log.txt`).
  When the pods run as another user than `qa batch`, it only writes there if the output directory exists (creating it
  would make it ours). A note written just as the pod starts can stay behind (the pod deletes the file when it
  starts). The server shows a driver's note only for a day after it's submitted: it doesn't follow drivers, whose
  submissions stay "submitted". [S, behaviour]
- The server only stops batches in namespaces listed in `QABOARD_KUBERNETES_NAMESPACES` (otherwise a warning), and the
  pending driver pod is only watched for 20s after it's submitted. When the driver fails to start in those 20s, the
  server deletes only its Job (`qaboard.io/role=driver`), like after: run Jobs its `qa batch` may have created keep
  running until the batch is stopped. [S, behaviour]

### Dask on other schedulers
- `--no-wait` and server-side stops on Slurm/PBS/SGE/HTCondor/OAR/Moab need those commands where the driver or the
  server runs; the backend image doesn't ship them. Old Torque truncates job names over 15 characters; Moab is assumed
  to run on Torque/PBS. [M, no change]
- OAR: the driver can't receive the environment (OAR has no option for it), and dask-jobqueue's 30-minute walltime
  stays unless `walltime` is set (`qa doctor` warns). [S, behaviour]
- Dask on Kubernetes needs the Dask operator; `KubeCluster` can't pick a kubeconfig context (only the current one);
  the scheduler pod asks for 1 CPU and 2Gi. [S, behaviour]
- The Dask scheduler is unauthenticated, and the tasks it holds carry the runs' environment, secrets included: the
  docs give a NetworkPolicy, which only helps on clusters that enforce them, and not between users of a namespace.
  Real fix: distributed's TLS security (a certificate per batch, in a Secret the pods mount). [M, behaviour]

### Celery and runs on the server
- Tasks and their results are pickles (`qaboard/runners/celeryconfig.py`). For workers it changes nothing: a task is a
  command to run, so whoever writes to the broker runs code there anyway. But `qa batch` also unpickles the results it
  reads, on the machine that started it. Keep the broker on a trusted network, with a password (it's opt-in, and not
  published outside the host by default). JSON would need new messages (tasks carry a `Job`), and a release where
  workers read both before clients send the new ones, then one that refuses pickles: `qa`, the server and the workers
  aren't upgraded together, and other apps send tasks to the same workers. `ssh_task` (`api/tasks.py`) is JSON
  already. [M, compatibility]
- From the server, stopping Celery batches only reaches the server's broker (`CELERY_BROKER_URL`): batches sent to a
  team's own broker or vhost keep running (broker URLs from batch data can't be trusted). [M, behaviour]
- Workers remember revoked tasks in memory: a worker started after a stop may still run the batch's queued tasks,
  unless workers use `--statedb`. Terminating running tasks needs Celery 5.3+ and the prefork pool. [S, behaviour]
- `qa batch` started by the server with `QABOARD_TUNING_RUNNER=local`/`celery` (opt-in since November 2026) runs as a
  detached process of the backend container: another replica can't stop it, and redeploying the backend kills it.
  Tuning with `lsf` and no bridge still runs `bsub` from the server's container. The web app says before people
  click when nothing would run a batch or a redo (`webapp/src/batchSituation.js`), except: the file browser's
  **Redo** (`files/`, its own page) still learns it from the refusal; on servers that run batches with LSF and no
  bridge, redo is grayed out even for runs an agent ran, which an agent would redo (the web app doesn't know who ran
  them); and a batch of a project whose agents are all offline is refused rather than queued for when one starts:
  `agents.expire_stale` only runs when an agent claims, after it marked itself online, so such a request would never
  expire and would run whenever an agent starts, days later. [M, behaviour]
- Listing a batch's tests in the form (`POST /api/v1/tests/group`) runs `qa batch --list` with the project's code
  when its entrypoint defines `iter_inputs`: only with `local`/`celery`, in the scrubbed environment, synchronously in
  the request (240 s at most). With other runners the form can't count the runs (`unlisted`): it could ask the runner
  (a Kubernetes pod) instead. [M, behaviour]
- The backend restores artifacts with `qa save-artifacts` in a git worktree of the commit (`CiCommit.save_artifacts`,
  "Restore the artifacts"), with the server's full environment: it runs QA-Board's `qa` on the repository's
  *qaboard.yaml*, not the project's code. [S, no change]
- On a server with `ingest.auth: token`, the web app can't start or redo batches through LSF (the bridge, or `bsub`
  from the server): their jobs don't get the server's environment, so no batch token (`tokens.RUNNERS_WITHOUT_TOKEN`),
  and `artifacts.runner_unsupported` refuses them up front, even when a shared HOME holds a `qa auth login`. The other
  runners get the batch's token (`tokens.mint_for_batch`): passing it through the bridge would lift this. [S, API]

### LSF
- A bridge template that leaves `{bsub_command}` unquoted after `ssh` (`ssh host {bsub_command}`) has its bsub
  options parsed twice, here and on the bridge host: a path with a space in `-o`/`-cwd` breaks (the job's script, a
  here-document, reaches ssh's stdin unchanged). Templates that put it in quotes get it escaped (`fill_bridge` in
  `qaboard/runners/lsf.py`). [S, docs]
- SIRC's `bsub_su` wrapper isn't in the repo (`sirc/runbooks/lsf-bridge.md`, in its site repository). The bridge path's
  environment isn't scrubbed like local dispatches. [S, no change]

### Site runners (`qaboard.runners` entry points; SIRC's `windows`, December 2026)
- `qaboard/runners/jenkins_windows.py` is a shim for the code that still imports the windows runner from `qaboard`
  (`qaboard.runners.jenkins_windows`, and `from qaboard.runners import JenkinsWindowsRunner` through the package's
  `__getattr__`): it is the site package's module (`qaboard_site_sirc.jenkins_windows`), or an ImportError that says where it went.
  Remove it once SIRC's scripts import the site package. [S, API]
- The windows runner's PowerShell (`powershell_line`) was run with PowerShell 7 on Linux only, in its "legacy" way of
  passing programs' arguments, which the script sets to match Windows PowerShell 5.1: never on a Windows host, through
  Jenkins, nor with 5.1 itself. It refuses commands with `||`, pipes, redirections or `$`: runs' commands have none,
  callers with their own PowerShell set `powershell` on the run context. [S, no change]
- The server stops and starts runs only with QA-Board's runners: a site runner's batches can't be stopped or redone
  from the web app (`runner_jobs.STOPPABLE_RUNNERS`, `redo._is_runner`), and say so as a warning. [M, no change]

### System metrics (`qaboard/system_metrics.py`, November 2026)
- Not tried on real clusters: LSF and Slurm cgroups, Kubernetes pods, NVML and nvidia-smi only through fakes in
  `tests/test_system_metrics.py`. Check a GPU job and an LSF job with cgroups, and a cgroup v1 node. [S, no change]
- `CUDA_VISIBLE_DEVICES` indexes are matched to NVML's indexes: CUDA counts the fastest GPU first unless
  `CUDA_DEVICE_ORDER=PCI_BUS_ID`. On machines with several GPU models we show the GPUs the run's processes use, but in
  a container we don't see their pids: the run can still be shown another GPU there. [S, behaviour]
- The process tree is found again at each sample (`psutil` `children(recursive=True)`, which reads every process of
  the machine): on hosts with thousands of processes, measure its cost. [S, no change]
- Older `qa` don't ignore *system.series.json* in bit-accuracy checks: mixed versions see differences. [S, no change]

### `qa doctor`
- No server version compatibility check (the server doesn't expose its version). It reads `QA_BATCH_LSF_QUEUE` and the
  like, but has no options for them (`qa batch --lsf-queue`), and doesn't read the batches' own runner settings. [S, behaviour]

## Webapp

- Tests' order and load (November 2026, with shuffled runs: `npm test -- --run --sequence.shuffle --sequence.seed=N`,
  and busy processes alongside). `ParallelCoordinates.test.jsx` ("offers a menu per axis") failed once with 12 busy
  processes on 4 cores: "Hide", clicked in a menu that was closing, did nothing. The test now opens the menu again for
  each step, but the failure didn't reproduce in 12 runs before or after the change: the cause is likely, not proven.
  Other tests click in Blueprint menus while they close. [S, no change]

- Found by an agent integrating a new project from the docs only (November 2026):
  - Metrics without a noise level: sub-millisecond timings of unchanged code are colored as 20-40% regressions in the
    Metrics diff. Benchmarks have "within the reported spread"; a per-metric tolerance (`Metric(..., tolerance=)`,
    metrics.yaml) would cover the rest, in the gate too. [M, API]
- Several references together (the image viewer's default once two references are stacked, "One at a time | Together"
  after the reference tabs, November 2026): only the image viewer shows them; every other viewer (videos, plots, text,
  benchmarks, flame graphs...) and the metrics still compare with the selected reference only. [L, behaviour]
- Since Together is the default, each stacked reference that stays ticked loads all its runs (slow for commits with
  thousands of runs), and adds one or two tiled image viewers per run card: past a handful of references, the page gets
  slow. Loading only the runs matched to the cards shown would help. [M, no change]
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

- Tuning: what describes the input, not a parameter (`input_like` in `webapp/src/components/tuning/analysis.js`,
  December 2026) is guessed: names like `roi`/`crop`/`bbox`/`region`, or values other than numbers each used by a
  single test. Left: no way for a project to say it (a qaboard.yaml list of parameters, or of input settings), so a
  batch on one image with many command lines still shows as a tuning.

### The app of `qa mcp` (`webapp/src/mcp-app/`, December 2026)
- **A third of the app is Blueprint's stylesheet** (510 of 1800 kB), most of it for components the bundled viewers don't
  use. It loads in a quarter of a second anyway; pruning it by the classes the bundle names would halve it. [S, MCP]
- **`qa mcp` and the app can be of different versions**: the app is the server's (`/mcp-app.html`), the tools are the
  `qa` that was installed. The app shows answers it doesn't know as text and falls back when a tool is missing, but
  nothing tests an old `qa` with a new app. With `npm start` there is no app until `npm run build:mcp-app`. The file
  is asked for without a token: a proxy that wants a login for the web app's files hides it, and the tools come
  without an app. [M, MCP]
- **`read_output` is listed to models by clients without MCP Apps** (they ignore `_meta.ui.visibility`). Its text says
  to call `look_at_output` and the files are only in `structuredContent`; a client that hands that to the model puts
  up to 8 MB in its context. No client capability says reliably that a host renders apps. [S, MCP]
- **Series, Plotly figures and logged media show a table and thinned curves**, not their viewers, which draw with
  Plotly (4 MB). Audio and video don't open. [L, MCP]
- **The image viewer streams only where the frame reaches QA-Board**: not from servers on plain HTTP under an HTTPS
  host, nor in hosts that ignore the domains the app declares (`_meta.ui.csp`). There: the images sent to the chat,
  at most 2048 px. The values written on pixels are the display's, 8-bit, never the image's own. [M, MCP]
- **A token for images per image opened** (`tokens.mint_for_images`): a row each in `tokens`, deleted by the jobs
  worker a day after it expires (`tokens.clean_up`; batch tokens stay, CI jobs' go after 90 days). It is in a tool's
  answer, that hosts may keep with the conversation: two images for an hour. Not tried on a real image server from a
  chat client, only on the tests' fake one. [S, Backend]

## Deployments, services, charts

- **The backend's container runs as root** (`backend/Dockerfile` has no `USER`): code that escapes the server's checks
  has all of the container, and the storage mounted in it. The server also needs it where it deletes or writes files as
  their owners on a shared storage (`fs_utils.as_user`: root, or `CAP_SETUID` and `CAP_SETGID`). A user of its own
  would mean changing who owns the files of existing servers' volumes. Possible steps: a `USER` for servers without a
  shared storage (`storage.shared_folders` off), dropping the capabilities it doesn't use in compose and the chart.
  [M, behaviour]
- **The headers of buckets' answers are hidden one by one** (`proxy_hide_header`, `services/nginx/snippets/qaboard-files-server.conf`):
  nginx can't keep only the ones we want without a module. A header browsers start to act on later would pass until it's
  added to the list. Only who writes to a bucket connected to a project could send one. [S, no change]
- **The docs site's build hangs silently** (`yarn build`, idle after the media plugin's "remote mode" line, no child
  process, no socket) with a `.docusaurus` cache from an earlier build of other docs; `rm -rf website/.docusaurus`
  fixed it (December 2026). Not reproduced on purpose; CI builds from a clean checkout. [S, behaviour]
- **PostgreSQL 12 is EOL**: compose defaults to 19, but SIRC and DSK pin 12 until they upgrade with dump/restore
  (known-issues.md); CI's docker job tests on 12 too until then. The chart still defaults to 16 (CloudNativePG, the
  embedded pod, backups): moving it changes existing releases' databases. [M, behaviour]
- **RabbitMQ 3 is EOL**: move to 4.x after `rabbitmqctl enable_feature_flag all` (known-issues.md). [S, behaviour]
- **Cantaloupe**: drop `services/cantaloupe/logback.xml` with 5.0.9. 5.0.6 fixed TurboJpegProcessor's 415 on
  non-JPEG output: check whether `ManualSelectionStrategy` in `cantaloupe.properties` is still needed (keep Java2d
  for JPEG: the pixel tooltip and diffs need exact values). [S, no change]
- **Limits per client on files** (`services/nginx/limits.sh`, `QABOARD_FILES_*`, December 2026): per address, in one
  nginx's memory (several proxy replicas each count their own: the limits multiply by the replicas). No budget of
  bytes per account or per day: nginx can't keep one, and many addresses still download a lot. Downloads that
  buckets send straight to browsers (`storage.bucket_redirect_min_mb`) aren't throttled, only the request that gets
  the signed URL (15 minutes, `buckets.DOWNLOAD_URL_LIFETIME`), nor what `qa`/agents download with commit artifacts'
  signed URLs. The web app's and docs' files, and the API's own downloads (input files, thumbnails: limited per person
  by `limits.requests_per_minute`) aren't covered. Refusals are logged on the proxy's stderr, a line each: a long
  attack fills Docker's log without `max-size`. A per-account byte budget belongs in the backend (count the bytes
  nginx sent per token/session from its log, refuse in `files/authorize`). [M, behaviour]
