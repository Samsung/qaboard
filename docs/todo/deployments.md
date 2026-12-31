# To do: images, deployments and sites

What each section means: [README.md](README.md).

SIRC's and DSK's overlays, runbooks and site packages (`qaboard-site-sirc`, `qaboard-site-dsk`) are private repositories,
cloned next to this one and mounted by compose with `QABOARD_SITE_DIR` and a `site-config` `additional_contexts`. Their
pipelines (SIRC's: `sirc/qaboard.gitlab-ci.yml`, `ci_config_path` on the mirror's project) deploy from the qaboard commit
they pin, and run the site package's tests against it.

What is under **Sites** in "To fix" is site-specific code still in the shared code. It is harmless for the others (it only
triggers on a site's project names, paths or files), but could become settings.

## To fix

### Deployments
- RabbitMQ (`rabbitmq:3-management`, compose and chart) is EOL. 4.x needs `rabbitmqctl enable_feature_flag all` on
  3.13 first, and has no classic mirrored queues.

### Sites
- webapp, tuning form (`components/tuning/registers.js`): pasted text with `=` rewritten as CDE registers (documented
  as a generic `key=value` paste). HW_ALG, the only active SIRC project relying on project-specific logic, sets its branch
  rule in its own qaboard.yaml: `tuning.branches: [develop, '*/*{subproject.name}*']`.
- webapp: the WebCDE button when outputs contain a `cde.sh` (`components/tags.jsx`), with `QABOARD_WEBCDE_INSTALLER`.
- webapp: projects with `data.legacy` (set by a one-off migration script) are hidden from the projects
  lists (`is_listed` in `explore/tree.js`).
- CLI: `WEBCDE_CONNECTION_ID` (`runners/celery_app.py`, `api/tasks.py`). Inputs with `/tv/` in their path get no metadata
  (`run.py`): it's to be fixed in the project.
- backend: commits of projects that end with `tests/products` don't save their artifacts (`CiCommit.save_artifacts`).
- Images: the `CDE_PACKAGE` build argument (`backend/Dockerfile`, `services/flower.Dockerfile`, CI's stand-in). The site
  packages depend on `cde` already, so it could go: the backend's build would then import `cde.image` some other way,
  and the sites' overlays stop setting it. It needs a build where `cde` can be installed. [S, no change]
- Default text files (`default_plaintext` in `manifests.py`) include one site's: `.cde`, `.iir`, `.dvs`. Removing them changes
  the hashes of these files with Windows line endings, so the comparisons with older runs.
- backend: `PYTHONWARNINGS` hides TLS warnings for everyone (`backend/Dockerfile`).
- services: nginx runs with the `uucp` group.

## To decide

### Sites
- **Which formats compare pixels only** (`md5_data`, from a site package's `qaboard.manifests`): bit accuracy does it for
  `.hex`, by name (`same_content.py`), the web app for all files (`sameData.js`), and says when only the pixels are the same.
  A site's other formats can't choose. [S, behaviour]

### Deployments
- **The backend's container runs as root** (`backend/Dockerfile` has no `USER`): code that escapes the server's checks
  has all of the container, and the storage mounted in it. The server also needs it where it deletes or writes files as
  their owners on a shared storage (`fs_utils.as_user`: root, or `CAP_SETUID` and `CAP_SETGID`). A user of its own
  would mean changing who owns the files of existing servers' volumes. Possible steps: a `USER` for servers without a
  shared storage (`storage.shared_folders` off), dropping the capabilities it doesn't use in compose and the chart.
  [M, behaviour]

- **The backend's image has the tests' dependencies** (moto, cfn-lint, sympy, pytest...): 200 MB of its 1.8 GB, because CI runs the
  tests in the image it ships. Without them (`uv sync --no-dev`), CI needs a `test` stage made from `production`: the tests then run in
  another image than the one deployed, with the same layers below. [S]
- **The chart asks for 4 GiB per backend replica** (`backend.resources.requests`): 8 processes and the jobs worker take 0.9 GB, before
  they decode images. 2 GiB would do, except on servers where people look at many big images at once. [S, behaviour]

## To check

### Deployments
- The helm chart (`charts/qaboard`) runs on kind in CI (`helm-e2e`), not yet on a real cluster.
  SIRC's Helm values (its site repository, `sirc/values.yaml`) have `TODO(sirc)`s, see `website/docs/backend-admin/kubernetes.mdx`.

### Sites
- The SIRC GitLab pipeline was written without access to SIRC's GitLab/runners: check on the first run that
  the registry is enabled (else `QABOARD_BUILD_ON_HOST=1`), and the one-time host setup in
  a site's runbooks (SIRC: `sirc/runbooks/deployment.md` in its site repository).

## Waiting

### Deployments
- Cantaloupe 5.0.8 (Java 21) ships a `logback.xml` that logs nothing with its Logback 1.6:
  `services/cantaloupe/logback.xml` is upstream's fix, put in the jar by the Dockerfile. Drop it with the next release
  (5.0.9). 5.0.6 fixed TurboJpegProcessor's 415 on non-JPEG output: check whether `ManualSelectionStrategy` in
  `cantaloupe.properties` is still needed (keep Java2d for JPEG: the pixel tooltip and diffs need exact values).
- PostgreSQL 12 is EOL (Nov 2024). docker-compose.yml defaults to 19 since December 2026; SIRC's production and staging,
  and DSK, pin 12 (`QABOARD_POSTGRES_VERSION`) until their dump/restore upgrade (a site's runbooks: SIRC's `sirc/runbooks/database.md`).
  CI's backend job tests on 12 too until then. The chart still defaults to 16 (CloudNativePG, the embedded pod, backups):
  moving it changes existing releases' databases.

## Known limits

### Deployments
- **The headers of buckets' answers are hidden one by one** (`proxy_hide_header`, `services/nginx/snippets/qaboard-files-server.conf`):
  nginx can't keep only the ones we want without a module. A header browsers start to act on later would pass until it's
  added to the list. Only who writes to a bucket connected to a project could send one. [S, no change]
- **Limits per client on files** (`services/nginx/limits.sh`, `QABOARD_FILES_*`, December 2026): per address, in one
  nginx's memory (several proxy replicas each count their own: the limits multiply by the replicas). No budget of
  bytes per account or per day: nginx can't keep one, and many addresses still download a lot. Downloads that
  buckets send straight to browsers (`storage.bucket_redirect_min_mb`) aren't throttled, only the request that gets
  the signed URL (15 minutes, `buckets.DOWNLOAD_URL_LIFETIME`), nor what `qa`/agents download with commit artifacts'
  signed URLs. The web app's and docs' files, and the API's own downloads (input files, thumbnails: limited per person
  by `limits.requests_per_minute`) aren't covered. Refusals are logged on the proxy's stderr, a line each: a long
  attack fills Docker's log without `max-size`. A per-account byte budget belongs in the backend (count the bytes
  nginx sent per token/session from its log, refuse in `files/authorize`). [M, behaviour]
- Base images (November 2026): Debian 13 trixie (backend, nginx), Alpine 3.24 (cantaloupe, vips, the web app's and
  website's rsync images), Node 24. The backend runs Python 3.14.
- The baseline migration is empty: a new database can't be built by `alembic upgrade head`. The app creates the
  tables when it's imported (`Base.metadata.create_all`), and `migrate.sh` stamps a new database (no data, no version)
  at the head. A database with data but no version makes `migrate.sh` fail: stamp it by hand at the migration it has.
- Deploys need docker compose ≥ 2.24 on the hosts and on the GitLab runner (`${VAR:+...}` interpolation,
  `pull --policy`). SIRC's hosts run Docker Engine 24 (API 1.43): fine, but not healthcheck `start_interval`.
- With docker compose, the proxy is recreated (a second or two of refused connections, more when the host is slow to stop
  and start it or its DNS is slow) when its image's nginx or Debian, or its settings in the compose files, change.
  Config changes are reloaded without a restart, although they make another image (`same_image` in `deploy.py`).
- nginx resolves the names in its `proxy_pass http://<host>` when it starts and at each reload, one after the other: a slow
  DNS makes deploys slower, and it doesn't start when one doesn't resolve. The deploy's output says when it takes 2s or more.
- Publishing:
  - PyPI: create a GitHub release with a tag matching the version (`pypy.yml`). Needs trusted publishing
    configured on PyPI, or a `PYPI_API_TOKEN` secret.
  - GitLab's manual `publish:PyPi` job (twine from planet31) is redundant with the GitHub release.
  - Docker images: `publish-docker-images` pushes to ghcr.io with `GITHUB_TOKEN`; Docker Hub is a mirror only with
    `DOCKERHUB_USERNAME`/`DOCKERHUB_TOKEN` secrets.

### Sites
- SIRC staging uses the shared storage, the LSF bridge and `/home/ispq/qaboard/shared` like production.
