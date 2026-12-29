---
name: dev-server
description: Start a local QA-Board development server from this checkout without docker compose (PostgreSQL, backend, web app), fill it with a small realistic dataset, sign in, and take Playwright screenshots of its pages. Use when you need to run, see or screenshot the web app or the API with data, check a change in the real app, run `qa` against a server, or need a PostgreSQL for the backend's integration tests.
---

# Run QA-Board locally, with data

`tests/scripts/dev.py` runs everything from this checkout, as processes, with its state in `.dev/` (gitignored):
PostgreSQL (the installed binaries, else docker), the Flask backend (reloads on code changes), the jobs worker, a
small proxy that does nginx's job, and the web app's Vite server (reloads too). Docker compose isn't needed.

```bash
uv run tests/scripts/dev.py up      # idempotent; cold: ~20 s (+1 min for npm install the first time)
uv run tests/scripts/dev.py seed    # ~1 min, once: prints the seeded pages' URLs
uv run tests/scripts/dev.py status  # what runs, URLs, credentials (--json)
uv run tests/scripts/dev.py down    # stop everything when you're done; `reset` also deletes the data
```

| | |
|---|---|
| Web app | http://localhost:3000 (`npm start`): proxies `/api` and `/s/` to the server |
| Server | http://localhost:5151: the API (flask on :5152) and the runs' files under `/s/`; app pages redirect to :3000 |
| Sign in | `admin` / `qaboard-dev` (admin). An API token is in `.dev/token` |
| Metrics | `curl http://127.0.0.1:5152/metrics` (flask's port: Prometheus's format, `backend/backend/monitoring.py`) |
| Logs | `uv run tests/scripts/dev.py logs backend` (also `webapp`, `proxy`, `jobs-worker`, `postgres`) |

Options: `up --no-web` (API only), `--no-worker`, `--port 5161 --web-port 3010` when the ports are taken (e.g. by
another checkout's server), `--postgres docker`, `--mcp` (also the remote MCP server, `qa mcp --http`, at
http://localhost:3000/mcp: its OAuth issuer is the web app's URL; `uv run tests/scripts/dev_mcp_check.py` checks it end to
end, like Open WebUI connects). The interactive view of `qa mcp` (the app) is served by the web app once it's built:
`cd webapp && npm run build:mcp-app`; without it, clients get text.
Errors say what's missing and how to install it.

## The seeded data
Made by the real `qa batch`, as CI jobs, from three tiny projects in `tests/scripts/dev_seed/` (git repositories in
`.dev/seed/`; their code reads each commit's `build/flags.json`):
- `dev/image-pipeline`: 3 commits on `main`, 2 on `feat/stronger-denoise`; batch `ci` (4 scenes x 2 configurations:
  PNG images, a Plotly profile, a text report, metrics `psnr`, `noise`, `halo`, `runtime`) and a `tune-strength`
  batch (`strength` x `sharpen`, 3 values each, on 2 scenes: Tuning Analysis, Visualizations "By parameters").
- `dev/photo-suite`: a batch of 70 photos on `main`, then `feat/guided-denoise` with failures, regressions, improvements,
  runs without a reference and ~50 unchanged runs: to work on long lists of runs.
- `dev/test-suite`: 2 commits on `main`, 1 on `perf/table-varint`; JUnit reports (a failing and a flaky test) and
  benchmarks, with their metrics.

`seed` refuses any server but the one `up` started (its database carries this server's id). To add data, change
`STORIES` in `tests/scripts/dev.py` or the projects, then `reset`, `up`, `seed`. `seed --force` re-runs the batches.

## Your own runs, psql, integration tests
`eval "$(uv run tests/scripts/dev.py env)"` exports `QABOARD_URL` and `QABOARD_TOKEN` (then `uv run qa batch ...` or
`qaboard.start_run()` send results here), `PG*` for `psql`, and what the backend's integration tests need, for
`cd backend && uv run python -m pytest integration_tests/<file>`: `BACKEND_TEST_MODE`, `QABOARD_TEST_DATABASE_URL` (they
create their own database next to ours) and `REDIS_*` (each test waits tens of seconds without a Redis that answers).

## Screenshots
```bash
node tests/scripts/dev-screenshot.cjs /dev/image-pipeline/commits .dev/shots/commits.png      # signed in as admin
node tests/scripts/dev-screenshot.cjs '<a URL seed printed>' .dev/shots/commit.png --full
```
It waits until the page shows no spinner or skeleton for 2 s, then prints the page's errors (failed requests, console
errors; it hides those expected here, see Limits). The first page after `up` takes ~30 s: Vite compiles the app.
Then Read the PNG to look at it. For your own Playwright script: `require('playwright')` works in cloud
containers (Chromium preinstalled); sign in with `context.request.post('http://localhost:3000/api/v1/user/auth/',
{form: {username: 'admin', password: 'qaboard-dev'}, headers: {Origin: 'http://localhost:3000'}})`, and set
`localStorage['qaboard.release-notes.last-seen'] = '9999-12-31'` if you use a production build (`npm run preview`).

## A project's bucket (bring your own bucket)
`backend/buckets.py` talks to S3: moto plays it (a dev dependency of the backend). It checks no signature, size or
checksum: `tests/realworld/s3/run.sh garage` tries your change on a real server (MinIO, Ceph...: its `README.md`).
```bash
(cd backend && uv run moto_server -H 127.0.0.1 -p 5999 &)                       # a fake S3, in memory
QABOARD_BUCKET_ENDPOINTS=http://127.0.0.1:5999 uv run tests/scripts/dev.py up          # the server may connect to it
AWS_ACCESS_KEY_ID=test AWS_SECRET_ACCESS_KEY=test backend/.venv/bin/python -c \
  "import boto3; boto3.client('s3', endpoint_url='http://127.0.0.1:5999', region_name='us-east-1').create_bucket(Bucket='team-results')"
```
Then connect it in a project's Admin → Storage (S3-compatible, any access key), and send a run with a file over
1 MiB (`qa upload`): the proxy relays bucket files under `/s/` like nginx does.

The image server on those files (no Docker needed; Java 21 is installed): download `Cantaloupe-5.0.8.zip` (URL and
checksum in `services/cantaloupe/Dockerfile`), replace `logback.xml` in its jar (zip it in; `jar uf` fails on its
module-info), and run `java -Dcantaloupe.config=<copy> -jar cantaloupe-5.0.8.jar` with a copy of
`services/cantaloupe/cantaloupe.properties` where `FilesystemSource.BasicLookupStrategy.path_prefix = /`,
`delegate_script.pathname` is the checkout's `delegates.rb`, and `http.port`, `FilesystemCache.pathname`,
`temp_pathname` and the log paths are yours. Start the server with the same `QABOARD_IMAGE_SERVER_SECRET` (16+
characters), give Cantaloupe `QABOARD_IMAGE_SERVER_BACKEND_URL=http://127.0.0.1:<flask port>`, then ask it for
`/iiif/2/<run folder>%2F<file>/info.json`. There's no access check without nginx.

## Limits
- No IIIF image server (`/iiif/` 404s, which only matters for images too large for the browser), no access checks
  on `/s/` files.
- Without network access to gravatar.com, avatars' requests fail with 500 (harmless).
- `docker compose -f docker-compose.yml -f development.yml up -d` remains the full stack (nginx, cantaloupe...).
