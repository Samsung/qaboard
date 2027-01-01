# To do: server and API

What each section means: [README.md](README.md).

The entries about the **settings API** (`qa api`, `backend/openapi.yaml`) were found while documenting its endpoints for
scripts and agents. It works, but its shapes vary by page. Making them coherent breaks clients: the web app and `qa` must
change with it.

## To fix

### Server
- **Upgrading a database older than migration c1e3a5b7d9f0 fails** (`column "missed" does not exist`): importing the app creates
  `batch_run_counts` and its triggers with today's function (`backend/run_counts.py`), then that migration updates `outputs`, and the
  trigger reads `outputs.missed`, which c8e0a2b4d6f9 adds later. Seen with a database at a7c9e1b3d5f8 (1.2.0). Dropping the three
  `outputs_counts_*` triggers before `alembic upgrade head` works: a later migration creates them again. Create these triggers only in
  migrations, or drop them at the start of c1e3a5b7d9f0. [S]
- **Results `qa` sends make 8 to 15 small queries each** (`save_output`, `report_output_progress` in `api/outputs.py`), 10 to 20 ms,
  as much of it in SQLAlchemy as in PostgreSQL. Runs from code send their progress every 10 s: a thousand at once take a CPU.
  No query stands out: read the project, commit, batch and run in one, or build the queries once like `_token_query` (`actor.py`). [M]
- **Parameters agents describe** (`backend/params_agents.py`): [S each]
  - `ask` puts a question back in the queue while `claim` takes it (between `_unqueue` and the CLAIMED `_write`): two
    agents can get it. Claim it with one Redis script, or skip the `_queue` when it's asked again.
  - Someone who looks at `MAX_WAITING` batches in 45 s gets a 429 for the next: drop their oldest question instead.
  - A commit still building can take several of the agent's places at once, a question each: share one build.
  - A question's token isn't revoked when the question ends in silence: it can read for up to 2 hours.
- **Describing parameters on the server** (`api/tuning_params.py`): [S each]
  - The lock of a killed worker lasts `COMPUTE_SECONDS + 30`: 290 s of "Reading the project's parameters…". Renew a short lock.
  - Each time the form asks again (`pending`), all the batches files are read and parsed again before the key is known.
  - `get_group` and this endpoint run `qa` with the same code twice (`describe_here`), and only this one limits how many
    run at once (`MAX_COMPUTING`): together they can take all the threads of a small server.
- `GET /commit/<sha>/compare` without `metrics` sends every number of each test in `reference_only`: 10 runs against 10,000 with 30 metrics is 10 MB
  (it was 0.1). Leave out their `metrics` unless asked, or cap the list and send a count: `qa gate` uses their names for rules on patterns. [S, behaviour]
- **Read the branches of commits only from `commit_refs`** (`backend/git_refs.py`): the release after the one with migration
  a4c6e8b0d2f5, once every server's worker has filled the history (`refs_saved` is null for no commit). Drop the fallback to
  `ci_commits.branch` in `on_branch`, `branches_query` and `outside_protected_branches`. Keep the column: it's the branch
  shown. [S]
- **Where branches and tags are now isn't known**, only which commits were tested on them. Opt-in, because names of branches
  say what people work on: a server setting, then one per repository (its root project's owners), a filter of the names to
  save, everything deleted when it's turned off. From push webhooks (they receive the ref and its commit, and drop them) and
  `git ls-remote`. Then `project.milestones` can protect tags without `git.clones` (today those cleanups skip the project). [M, behaviour]
- The web app shows one branch per commit and no tags; the search's `branch:` only looks at that branch (`search.py`). [S]
- `git_refs` keeps the names of branches whose commits were all deleted. Deleting them must not race with results
  that arrive on the same branch (foreign key). [S]
- **Files deleted from a scan outside of batches' folders aren't in any project's audit log** (`in_projects`,
  jobs/storage_actions.py): folders next to the commits' in a project's storage, or in a commit's folder but not in a batch's.
  Projects can share a storage root, and sub-projects are in their parents' folders, so their path isn't enough to say
  whose they are. Say it when only one project saves there. Smaller folders than the scan's `min_size_mb` aren't known either. [S]
- **Transactions open during slow work** block the migrations of the tables they read (`end_transaction`, `backend/database.py`).
  Fixed in `hard_delete`, `delete_runs` (one run at a time: `Output.delete` still reads, then deletes), `measure_deleted`
  and `artifacts` (one commit at a time). Not checked: `delete_paths`, `delete_exports`, `index_inputs`, and the requests that
  read or write files after a query. The migrations' logs now name them ("waits for a lock held by session"). [M]
- CI checks the types of `backend/backend` (`uv run ty check --project backend`), not those of `backend/tests` and
  `backend/integration_tests`: add them to `include` in `[tool.ty.src]`, `backend/pyproject.toml`. Relationships of the models
  aren't annotated either: ty reads what they give as unknown. [M, no change]
- An OIDC sign-in whose user name claim is like `@example.com` creates an account with an empty name: `oidc_account`
  (sign_in/accounts.py) checks the claim before it keeps the part before the `@`. Refuse it (`sso_misconfigured`). [S, behaviour]
- `trigger_jenkins_build` holds a uwsgi worker for 5-30 s (sleeps, then polls Jenkins' queue), but for clients that send
  `wait: false` and follow the queue item (the web app). Left: the windows runner, once per run (in qaboard 1.2 it takes
  "pending" for a build that ended, and only knows the queue item, which Jenkins forgets ~5 minutes after the build
  starts; batch tokens can't check queue items, `batch_token_jenkins_status_limits`), and `recreate_artifacts`, which
  keeps the build's page as its link. [M]
- The analysis of image values (`backend/image_analysis.py`, `/api/v1/output/image/analysis` and `/highlight`) reads the
  whole view in the request, in a uWSGI worker: for 200 MP, ~2-4 s of CPU for a raw, 3 times more in color, ~150 MB of temporaries.
  Browsers keep the answers (ETag), nothing is cached on the server: other people compute them again. `np.bincount`, half of
  the time, holds the GIL. No cap on the view's size. Floats' percentiles come from 65536 bins (exact for 8/16-bit integers). Without the site's
  reader, 16-bit color PNGs are read by FFmpeg (PyAV) and color TIFFs by tifffile (`backend/images.py`); whether the
  site's reader keeps 16-bit color PNGs/TIFFs wasn't checked. [M, performance]

## To decide

### Server
- **Audit what describes parameters?** `POST /api/v1/tests/params` runs the project's code, maybe on a team's machine, and is
  in `NOT_AUDITED` like `get_group`. The rule says that an endpoint that runs code is audited. [S]
- `qaboard_clean_untracked_outputs` deletes the old commits' folders, also those of runs QA-Board tracks, without marking
  them as deleted. It keeps whole commits with a milestone, but not the runs outside their commit's folder. Skip the
  folders with tracked runs (`run_folders.other_runs_in`), mark them, or remove the command: scans find untracked runs?
- **History page with outputs** is ~1.4 s and 20 MB for 25k outputs (backend/benchmarks/bench_api.py, 2.5 s before
  outputs were serialized from SQL rows, `outputs_of_batches` in models/Output.py). What's left: serializing
  (~0.4 s) and `ujson.dumps` (~0.15 s), and ~0.7 s to aggregate 6 metrics the first time (then only for batches whose
  runs changed: `_cached_aggregates` in models/Batch.py). Trimming what's sent, or
  paginating outputs, needs the web app's history to change. [M, API]
- **Aggregating metrics the first time** is what's left of slow lists of commits: ~5 µs per run for 4 metrics (~1.7 s for a
  page of 50 commits with 300k runs), on PostgreSQL 12 and 19, then only for batches whose runs changed (`_cached_aggregates`). A page
  nobody opened for a week, a Redis that lost its data or other main metrics pay it again. Reading it in parallel or a
  batch at a time isn't faster. Options: keep the aggregates in PostgreSQL, compute them in a job once a batch ends, or
  show the list first and its metrics after. [M, performance]
- **Sorting all the runs of a project by a metric or their duration** (`GET /runs?sort=`) reads them all: 1 to 3 s for 1M runs. An index
  per main metric would make it immediate, but projects choose their metrics, and each index slows every new run down. [M, performance]
- **Bit accuracy with nothing to compare**: a reference whose *manifest.outputs.json* lists no file fails
  `qa check-bit-accuracy` (undecidable for the gate). These still pass without `--strict`, with "0 files compared": the
  reference lists only files that aren't checked (*run.json*: a run that crashed before it made any), the new run's
  manifest is the empty one, or the folders are compared without manifests and one is empty. Failing them also fails
  commits that add their first checked file, or remove the last. [S, behaviour]
- Project ids and clones are not qualified by host: two hosts with the same `group/repo` share a project. Tokens are
  shared by all users (no per-user OAuth). See docs/git-hosts-roadmap.md. [L, behaviour]
- **Namespaces aren't tied to the git host's groups**: whoever first creates `group/repo` in QA-Board has the server clone
  the repository `group/repo` with its tokens (`git.clones`, off by default), and show or start its CI jobs
  (`actions.ci_jobs`). Real fixes: prove the group is yours (signing in with the git host, a CI job's identity, a
  GitHub App), or a git token per project in its secrets. [M, behaviour]
- **Clones could go** (`git.clones`, `git_utils.Repos`): only cleanups need them to be right, for the commits of
  `project.milestones`. `qa` could send these with results, from the user's own checkout. [M, behaviour]

### Settings API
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
- **Credentials stay in the web app**: access tokens, service accounts and the CI jobs they trust are
  `session_required`, so an agent setting up a project's CI still needs a person in the web app for those. Opening
  them to admin-scoped tokens (audited) is a decision, not a fix. [S, decision]

## To check

### Server
- Gitea's avatar URL, the Bitbucket signature header and the Gitea/Bitbucket payload fields were written from their docs
  and tested on sample payloads only: check them against real servers. [S]

## Waiting

### Server
- **python-dateutil stays at 2.9** in both uv.lock files: celery 5.7 requires exactly 2.9.0.post0. Nothing here needs
  dateutil 3 or 4. [S, no change]
- **sentry-sdk is held at 2.x** in both uv.lock files: 3.0 is a major release, not yet reviewed. [S, no change]
- The backend still uses ~220 legacy `Model.query` calls: SQLAlchemy 2.1 keeps them, but `select()` is the way
  forward if a future version deprecates them. [L, no change]
- The ci_commits `deleted` column was renamed `artifacts_deleted` (c4e6a8b0d2f3): the API sends both. Drop
  `deleted` from `CiCommit.to_dict` and openapi.yaml once clients older than January 2027 are gone. [S, API]

## Known limits

### Server
- **Flask and uWSGI stay** (measured in December 2026, 8 processes of 4 threads on 4 cores, 800 projects, 720k runs). Flask takes
  0.07 ms of a request, our smallest endpoint 1.6 ms of CPU, almost all in SQLAlchemy and PostgreSQL: FastAPI can't make it faster, and next to
  Flask (uvicorn, a2wsgi) it takes 1.6 GB instead of 0.7, as its workers import the app each on their own. So do Granian's. Gunicorn takes the same memory
  (`preload_app`, `gc.freeze()`) and answers pages ~10% faster under load, small requests up to 1.8 times when processes outnumber
  cores (uWSGI goes round them all, Gunicorn keeps using the warm ones), but has no harakiri for threads, no `cap` to copy files as users, no
  offload threads. If uWSGI has to go (it's in maintenance mode), it's the one to try. Free-threaded Python needs uWSGI, psycopg2, python-ldap,
  xmlsec and google-re2 to support it. malloc's arenas (`MALLOC_ARENA_MAX`), jemalloc and lazy imports don't save memory: what the
  master imports is shared. `backend/benchmarks/bench_memory.py` measures it.
- **The analysis of a whole view of 200 megapixels** (`/output/image/analysis`) takes seconds: every pixel counts. Decided: its
  numbers are exact, never estimates from some of the pixels.
- Runs sharing a folder (`backend/run_folders.py`): before deleting a run's folder, the server doesn't find runs whose
  folder was never saved (`output_dir_override` null, before 2020), nor those saved under another path to it (symlinks),
  but in what scans found, for runs in commits' folders.
- Limits (`backend/limits.py`): new runs per project and day are counted when a run is created, before its commit: a
  request that fails afterwards still counts. Without Redis each process counts on its own (the limit is looser).
  Requests are counted per person in fixed minutes (twice the limit can pass across two minutes), anonymous clients per
  address (people behind one address share it; `QABOARD_TRUSTED_PROXY_HOPS` must be right behind an ingress), and a
  run's file uploads count like any request: a batch of many small files waits. The web app shows no usage of the limits
  per day and minute (runs per person and month: Storage usage → Quotas). Runs per person and month: results sent
  without a token (`ingest.auth` off/warn) count for no one; people are counted from when a limit applies to them; no
  email at 80% (only `qa`'s warning). [M, behaviour]
- Maintenance (`backend/maintenance.py`, December 2026): read-only mode refuses by method (POST, PUT, PATCH,
  DELETE, with a list of exemptions): GETs that write still do (sign-ins' callbacks, caches), a `POST` that only reads
  and isn't in `ALLOWED_WHILE_READ_ONLY` or marked `@reads_only` is refused. Heartbeats and progress are refused too:
  `qa` doesn't retry them, runs only catch up at their next report. The backend doesn't start while its database is
  down (`Base.metadata.create_all` when it's imported): nginx answers `unavailable` meanwhile. The web app learns of a
  new banner or read-only mode when it fetches the config again (up to 5 minutes), or at a refused change. In the web
  app read-only mode is handled in the HTTP layer only (a banner, failed actions say why): buttons that change things
  aren't disabled. Turning read-only mode on with `QABOARD_READ_ONLY` isn't in the audit log (settings saved in the
  page are). [M, behaviour]
- Commit search uses `ILIKE` over the project's commits (~40 ms for 5k commits). For projects with 100k+ commits, add
  `pg_trgm` GIN indexes on `message`/`branch` (needs `CREATE EXTENSION pg_trgm`). [S]
- **The project's configuration follows the commit the server saw last on the reference branch** (`backend/project_config.py`),
  not git's order: the server has no clone to ask. An old commit tested for the first time on the reference branch (a bisect in
  the CI) brings its *qaboard.yaml* until the next commit, and so do late results after a push webhook brought a newer one. A
  commit first tested, on another branch, before one the project already follows isn't followed. On a project that didn't
  follow any commit yet, a commit someone made on their own reference branch and didn't push can count as the latest:
  the CI's older ones aren't followed, the next new one is. Projects without any
  configuration only take their first from a commit the server didn't know. [M, behaviour]
- **Milestones the cleanups can't see**: personal milestones that versions before the milestones table kept in
  browsers are moved to the database (`POST /api/v1/milestones/import`) only once their owner opens the web app in that
  browser: until then, *Delete old results* doesn't know them. Deleting a user leaves their personal milestones without
  owner (`user_id` `SET NULL`): they are still protected, but nobody sees them in the lists anymore. Re-running a
  milestone's batch with `--action-on-existing run` replaces its runs. [M, behaviour]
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
