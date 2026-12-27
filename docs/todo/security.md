# To do: security

What each section means: [README.md](README.md). How to report a vulnerability: `SECURITY.md`.

## To fix

- SIRC's `metabase.yml` (its site repository, qaboard-site-sirc) has default passwords (`metabase`, its database and backups) and publishes Metabase's
  database on port 5434 of the production server. Read the password from `.env` (`MB_DB_PASS`, `POSTGRES_PASSWORD`) after an
  `ALTER USER metabase PASSWORD ...`, and drop the port (or bind it to 127.0.0.1) once nobody connects from elsewhere. [S, behaviour]
- **pgAdmin** (`dpage/pgadmin4:9.20`): since 9.18 it only signs `X-Pgadmin-User` in to a *webserver* account,
  from `WEBSERVER_TRUSTED_PROXIES`. `services/pgadmin/entrypoint.sh` makes that account (named like the default one,
  so it shares its storage folder and `.pgpass`) once pgAdmin is up, in the background: for the first ~30 s after
  a container starts, admins get pgAdmin's sign-in loop. A later pgAdmin that changes `setup.py add-external-user`
  or `load-servers --auth-source` breaks it again: try the sign-in at `/pgadmin4/` before changing the version. Next:
  `WEBSERVER_SHARED_SECRET` (nginx sends it in `X-Pgadmin-Webserver-Secret`, services/nginx/snippets/pgadmin.conf). [S, no change]
- **`scripts/dev.py` servers can be signed in to by others**: they listen on loopback only, but with fixed credentials
  (admin `admin`/`qaboard-dev`, PostgreSQL `qaboard`/`password`): other users of a shared machine can sign in as
  admin. Fine on a laptop or a container. Next: a random admin password saved in `.dev/` (0600) and shown by
  `status`, once agents' docs stop relying on the fixed one. [S, dev only]

## To decide

- **Users' files are served in QA-Board's origin unless admins set `QABOARD_FILES_URL`**. `QABOARD_SANDBOX_HTML` (on
  by default since November 2026) sandboxes their HTML, SVG and XML (`services/nginx/conf.d/qaboard-files.conf`, the
  HTML and plotly viewers); `QABOARD_FRAME_HTML` (December 2026, on with the sandbox) answers top-level navigations to
  them with the file page, under a "who uploaded it" header. Since December 2026, `QABOARD_FILES_URL` serves what
  browsers open in a tab from a host per project on another domain, signed in with a cookie of that host
  (`backend/files_host.py`, `snippets/qaboard-files-host.conf`, [docs/design/user-content-host.md](../design/user-content-host.md)). Left:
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
- **Anonymous results**: where `ingest.auth` is `off` or `warn` (the default is `token` since November 2026), anyone can send results to any project, and through
  the `qaboard_config` they send, add hosts to the integrations' allow-list or Jenkins jobs that anonymous `qa` may start.
  They can also replace existing runs, sent with a token or not: runs are found by what anyone can read about them
  (`Output.get_or_create`), and the anonymous request repoints the run's folder. Only runs that sent their files over
  HTTP are protected (403 `ingest_token_required`). Per-project ingest policies and CI OIDC trust are milestone M5 (docs/design/user-management.md). [M, API]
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
  organizations save it off (first_admin.py `PROFILES`). Servers of one organization keep it on: many
  share a storage with their runners, and projects made by older versions of `qa init` set `storage: /mnt/qaboard`,
  which a server without shared folders refuses (`qa` then says to set `storage: upload`; it doesn't fall back to
  uploads). Next:
  check those folders against the project's own storage settings. [M, behaviour]
- **Personal namespaces are named after user names**, first come, first served (like GitHub): reserved names
  (`projects.RESERVED_NAMES`, `namespaces.reserved`) and names that differ only in case from an existing namespace
  are admins' only, but any other name goes to the first to sign in with it. User names aren't de-duplicated across
  sign-in methods: whoever takes `acme` first (local sign-up, GitHub) stops another provider's `acme` from signing in
  (`account_exists`) until an admin links or renames. A scheme apart for personal namespaces (e.g. `~alice`) would end
  the collisions, at the cost of existing ids and links. [S, behaviour]

## Waiting

- **`json_typeof(jsonb)` in the `public` schema** (migration `d3f5b7c9e1a4`), for older versions' queries during a
  rolling deploy or after a rollback. It doesn't shadow the built-in (other argument type), but on PostgreSQL < 15
  every role can create functions in `public`: databases shared with other roles (e.g. a BI tool's) should
  `REVOKE CREATE ON SCHEMA public FROM PUBLIC`. models/Output.py adds the shim to new databases too: drop both, in a
  later migration, once versions from before November 2026 are no longer supported. Metabase questions written with
  `json_*` functions on `outputs.metrics` need `jsonb_*` now. [S]

## Known limits

- **`compare_files` of `qa mcp` reads URLs a model writes** (`qaboard/public_hosts.py`, `evidence_files.py`): text in a
  log can ask the model to put what it read in a URL's query. What guards against it: chat apps show a tool's arguments
  and ask, tools' answers are quoted as data, and admins turn URLs off for the remote server
  (`QABOARD_MCP_URL_HOSTS=none`). On a person's computer it also reads what their network shows without signing in. Through an
  `HTTPS_PROXY`, the addresses are checked before the request, and the proxy resolves the host again. [S, MCP]
- The gate takes which way is better, and the targets of the project's limit, from the reference commit. Whoever runs that commit with other definitions in their
  code, e.g. local changes, changes them (`save_metrics_definitions`: a commit has the last definitions sent), until its
  runs are sent again. Owners who choose the direction in Admin → Quality aren't affected; targets have no such setting.
- A commit can stop returning a metric, or the reason in `missed`: its runs then miss nothing, and `max_missed_runs` can't
  tell. A `min` or `max` rule on the metric fails without values.
- **What outsiders can still tell with `projects.hide_from_outsiders`** (`integration_tests/test_access_matrix.py` lists them):
  where `projects.create` lets outsiders create the name, results sent to it can't be refused like a missing
  project. [S]
- **Thumbnails record what they find for anyone who reads the project**: `GET /inputs/<id>/thumbnail`
  (`remember_file_state` in `api/inputs.py`) marks an input missing, or its folder unreachable, which hides it here
  and in the projects that share it. It is what is on the disk, one input per request, but a viewer of a public
  project can make the server look at its inputs' folders. ("Check files", the same for every input at once, needs
  the developer role since December 2026.) Thumbnails and `GET /inputs/<id>/facts` also record the size of the input's
  image (`record_image_size`, read from its header or its decoding), which boxes are then checked against: the file's
  own size, also one input per request. [S]
- **SSH session tasks on servers set up before December 2026**: `POST /api/v1/task/celery/<id>` (`api/tasks.py`, for
  WebCDE) starts a task that holds a Celery worker for any signed-in user: the task has no project to check a role
  against. New servers save `actions.ssh_sessions` off; older ones keep it on until admins turn it off. [S]
- **Who speaks for a project** (`backend/sender_trust.py`, December 2026: a commit's uploaded artifacts belong to
  their sender; with `projects.configuration_from: verified`, that new servers choose, the project's configuration follows
  the reference branch only from owners, service accounts and CI jobs verified on that branch). What is left: existing
  servers keep "anyone", since their CIs run as people; which commits are on the reference branch is what CI jobs'
  environment variables say, so a developer can move one there, which references, trends and cleanups follow; a developer can still send the artifacts of a commit before its CI
  does, and batches started in between run them (only the Artifacts view says who sent them, not the form that starts
  batches); artifacts in a storage shared with clients are the filesystem's to protect; a project
  without a configuration takes its first from whoever sends one; servers that accept results without a token
  (`ingest.auth`) have nobody to tell apart; when the CI replaces a developer's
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
  - **Integer ids are still in answers** unless `api.hide_integer_ids` is on (`docs/design/public-ids.md`), next to the
    public ids of runs, batches, users, milestones and the other objects: who can read an object learns its sequential
    id. Off on new servers too: `qa` before 2.0.0 (December 2026) sends no `qaboard/` User-Agent, so the server can't
    tell it from scripts and doesn't refuse it (`integer_ids.outdated_client`): it gets public ids where it expects
    integers, and fails. `qa` 2.0.0 sends it, with `X-QABoard-Ids`. Save the setting on new servers once older ones are
    rare (or refuse requests without the header on the endpoints only `qa` calls). Bodies sent by older clients (a
    collection's `inputs`, exports' `ids`) carry integers too. [M, API]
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
  - **Run folders' paths** name the project and commit, to whoever has the URL of a file or an image. [S]
  - **Response times** differ between existing projects (access checks, queries) and missing ones. [S, no change]
  - **Paths in answers**: runs' `output_dir_url` and the upload folder (`QABOARD_UPLOAD_ROOT`) are shown to whoever
    reads the run, which also tells the server's storage layout. [S, no change]
- **Agents that aren't developers just stop** (agents.py `AGENT_PERMISSION`, `runs.ingest`): migration 9d1e4c7a2b35
  made developers the agents set up as viewers, from their own grants only. One that was a viewer through a group, the
  project's visibility, or a token pattern like `acme/cam*` gets no batches and leaves the project's agents: people see
  "no agent". `qa agent run` says it when it starts (`agents.not_allowed`), not when the role changes later. [S, behaviour]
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
  assertions (its `jwks_uri`) isn't done (joserfc, which ci_trust.py and oidc.py use, can). An app admins revoked can't
  be allowed again (its row stays revoked, like registered apps'), short of the database. With `*` in
  `oauth.client_metadata_hosts`, unauthenticated authorization requests make the server fetch documents from any public
  host (5 kB, no redirects, not cached until a user allows the app): limited only by the API's rate limits.
  [S, behaviour]
