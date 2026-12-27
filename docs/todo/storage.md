# To do: uploads, buckets, exports and quotas

What each section means: [README.md](README.md).

- **Results sent over HTTP** (`storage: upload`, `qa upload`). Design: `docs/design/ingest-upload-sdk.md`. Tested with a fake
  server, and end to end in CI's `docker` job (`.github/scripts/uploads_e2e.py`: `qa upload`, `start_run()`, `qa run` with
  `QA_STORAGE=upload`, a bit-accuracy check, a killed run, batches started from the web app). Not on Windows, nor on any
  object storage mount.
- **Buckets projects bring** (`backend/buckets.py`). Design and what is left: `docs/design/bring-your-own-bucket.md` §5.
- **Quotas** (`backend/quotas.py`). Design and what isn't there: `docs/design/storage-quotas.md` §6.

## To fix

### Buckets projects bring
- **Files in parts are sent one at a time** (their parts 4 at once): a run with many files over 100 MiB doesn't
  overlap them. No resume across process restarts: a run that dies mid-file starts that file again.
- **No metric and no background re-test**: a key that stops working shows when runs fail, or when an owner clicks Test.

### Quotas
- **Commits' artifacts aren't counted** (`quotas.admit` gets no run to attach their size to), only refused when the
  project is already full. Keeping a size per commit would fix it. [S]
- **Runs on the server's storage count at least what they were allowed to send** (`storage_received`, design §3):
  a file sent twice (overwritten, or sent again after the connection dropped mid-file) counts twice until the run
  starts again or some of its files are deleted. Measuring the run's folder when it ends would be exact, at the cost
  of a walk of its files. [S]
- **A run that goes on after it ended (`--keep-previous`, `resume=True`) can count twice until it ends again**: before
  the jobs worker counted its end, what it sent is in `storage_admissions` and in the size it said (`data.storage`);
  after its files were deleted, it counts the size it said before. [S]
- **A file refused after its run started again can hide another**: `quotas.release` takes its size off what the new
  attempt sent, though `starts_again` had already forgotten it. It takes a run started again in the middle of an
  upload that then fails; the run counts the size it says once it ends. Release only what the attempt sent. [S]
- **Emails when a quota fills** (`backend/quota_alerts.py`) are sent after the storage usage job only (not when a
  running run fills it), for the 500 biggest projects and people, not for members' quotas, and to the users who
  own a project (groups with the owner role aren't expanded). No Prometheus metric. [S]

## To decide
- **Should old scans and jobs be deleted by default?** Admins choose: a schedule of `clean_history`, offered in Admin → Storage →
  Database. Without it, scans' rows (`storage_scan_entries`) and jobs still pile up on servers nobody looks at.

### Results sent over HTTP
- `qa sync --input` sends a run's *metrics.json*, not its files: for a run the server never heard of, it makes a run that
  passed and has no files. It should go through `qaboard/unsent.py` like `qa sync <folder>`, once we decide which
  attempt it is for the server (`attempts.is_same_attempt`). [S, behaviour]
- Runs that stay *pending* because their `qa run` never started (a job the cluster lost, `qa batch --no-wait`) are never
  failed: `heartbeats.fail_silent_runs` only looks at runs that started, since a queue can last for days. `qa batch`
  settles its own when it waits for them. [M, behaviour]
- No deduplication (a bit-accurate rerun sends everything again), no resume inside a file: files over
  `QABOARD_UPLOAD_MAX_FILE_MB` are refused. [L]

### Quotas
- The roadmap calls storage quotas experimental, but their docs pages and release notes don't. Decide which is
  right. [S, docs]

## To check
- **Giving the space back after deleting old scans** (`clean_history` with `compact`, `VACUUM FULL`) was tried on a database of
  174 MB only: how long it locks the scans' and jobs' tables with tens of GB isn't known, nor how long Admin → Projects takes to
  count the inputs and commits of a server with millions.

### Buckets projects bring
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
- **The chart and docker compose weren't run** with these changes: the proxy's `resolver` comes from the pod's or
  container's `/etc/resolv.conf` (`configure.sh`, into `snippets/qaboard-resolver.conf`); check `helm-e2e` and the
  compose smoke tests. `nginx -t` passed on the configurations `configure.sh` generates for the default, the sites',
  the example's and the chart's rendered conf (December 2026).

### Quotas
- **Only tested on moto and the dev server**: never with several uWSGI processes under load. Processes share what
  they admit every 2 s and cache usage 60 s: the overshoot under many parallel runs wasn't measured. [M]

## Known limits

### Results sent over HTTP
- `qa upload` keeps a copy of what it sends in the project's (or the current folder's) *output/*, like any shared
  run: CI workspaces don't mind, laptops may. [S, behaviour]
- Left by the security reviews of the endpoints that write files (first three in `backend-admin/uploads.mdx`):
  - uploaded HTML, SVG and XML run as the people who open them where admins turn `QABOARD_SANDBOX_HTML` off. `/s/`
    sends `nosniff` [S, behaviour];
  - with `QABOARD_TUNING_RUNNER=local` or `celery` (opt-in, warned about in Admin → Settings), anyone who can send a
    project's artifacts or start its batches runs code as the backend's account and reads its files (only the
    environment is scrubbed) [M, behaviour];
  - no limit on the number of files (inodes), and the free-space check isn't atomic with concurrent uploads [M];
  - the tokens of batches started before their limits (`tokens.run_allowed`, `output_dir_allowed`, December 2026)
    still change any run of their batch, saved anywhere under the storage roots, until they expire (a day unused, 30
    days at most) [S];
  - in the chart, the backend's NetworkPolicy (`backend.networkPolicy`) keeps other pods from its uwsgi port only
    where the network plugin enforces NetworkPolicies (CI renders it; nothing checks it is enforced); ingress
    controllers other than ingress-nginx (whose request buffering the chart turns off) may buffer bodies before nginx
    checks tokens [S];
  - commit ids aren't normalised: `CiCommit.get_or_create` looks them up case-sensitively, so an upper-case id, or a
    short id sent before the full one (`qa` completes them, scripts may not), creates another commit (batch tokens need the exact full id, and
    never create commits or projects). Lowercasing for everyone would move shared-storage folders, which both the
    server and `qa` derive from the id as given, and orphan existing upper-case rows [S, behaviour];
  - a SIGKILL (or uWSGI's harakiri) during a write leaves a `.qaboard-upload-*` file next to it: not served, and
    removed by the jobs worker after a day (only when it runs). [S]
  - files show as they arrive, and a run started again while its previous attempt still sends gets the old
    attempt's late files (`ingest-upload-sdk.md` §3 item 6) [S-M];
  - uploads share uWSGI's threads with the web app, with no limit per token (§3 item 4) [M].
- The **Output files** of a run list what its manifest says, also files the server doesn't have (`data.files_missing`):
  opening one is a 404. We save how many are missing, not which. [S, behaviour]
- A server that dies during a run's last requests in CI is waited for up to 10 minutes by each `qa run` of the batch,
  one after the other when they run one at a time (`QA_MAINTENANCE_WAIT` shortens it). [S, behaviour]
- Files a run removed after they were sent (`outputs.live`) stay on the server. [S, behaviour]
- A run killed without a chance to say so (SIGKILL, a lost machine) is failed after `QABOARD_SILENT_RUN_TIMEOUT_MINUTES`
  (`backend/backend/heartbeats.py`), with the files it sent: only runs from clients that send heartbeats, and only when
  the jobs worker runs. Its files are not cleaned. [S, behaviour]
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

### Buckets projects bring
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
- **The SHA-256 of files sent in parts isn't checked by the storage** (S3 has none for multipart objects): only the
  parts' sizes and the object's size. A file changed while sent is sent again by the next sync, but a corruption the
  same size would only show when someone compares with the manifest's hash.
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
- **A server that includes `snippets/qaboard-files.conf` without `qaboard-files-server.conf`** passes `nginx -t`,
  then answers 500 for every missing file: nginx can't make the `error_page` depend on the other snippet.
  `tests/test_nginx_snippets.py` checks the repository's configurations; sites with their own must include both.

### Quotas
- **Shared-storage runs are never refused**: they don't ask the server. Sites that only use a shared storage get
  the views and the requests, not the enforcement.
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
- **Cost estimates are one price times bytes**: storage classes, lifecycle and egress are ignored; list prices in the
  bucket form's hint (S3, R2) are typed in the code and will age.
