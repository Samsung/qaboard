# Bring your own bucket: projects' files in object storage they own

Status (2026-12-01): built, experimental, announced in the February 2027 notes. Commits' artifacts go to buckets
too, by purpose (§5 item 3, done). This implements option A of
`docs/design/ingest-upload-sdk.md` §4 ("If the server ever talks to object storage itself"), for what speaks S3's
API. §1 is what exists and where, §2 the decisions, §3 the threat model, §4 what other tools do and what we took,
§5 what is left, §6 quotas (built: `storage-quotas.md`).
User docs: `website/docs/storage/buckets.mdx`; admins: `website/docs/backend-admin/uploads.mdx#buckets`.

## 1. What is built

A project's owners connect a bucket in the project's Admin → Storage. From then on:

```
qa (CI, laptop)                 QA-Board server                         the project's bucket
  POST /output/ (storage: upload) ──► chooses the run's folder; remembers
                                      outputs.storage_url = s3://bucket/prefix/<project>/-/<commit>/output/.../
  PUT  /output/<id>/files/log.txt ──► index files and small files: the server's storage, as before
  POST /output/<id>/upload-plan   ──► for each big file: a URL signed for that key, size and SHA-256 (1 h)
  PUT  <signed URL> ───────────────────────────────────────────────────► the bytes never cross the server
       files from 100 MiB: an upload in parts (the server starts it), a URL per part signed for its size;
  POST .../upload-plan/parts      ──► the next parts' URLs (500 per answer), or again when they expire
  PUT  <part URL> x N, 4 at once ──────────────────────────────────────► ETag of each part
  POST .../upload-plan/complete   ──► completes with the ETags, checks the object's size (or .../abort)
  POST /output/ (ended)           ──► the run ends: no request to the bucket
                                    jobs worker (bucket_moves.py), seconds later: each file but the manifests,
                                    metrics.json, run.json: upload, HEAD (size) ──────────────────────────────►
                                    then, row and file locked, unlink if unchanged; data.files_moved, and
                                    lists the run's prefix: data.storage_bucket (bytes, as the bucket says)

browser  GET /s/<run folder>/big.png ─► nginx: not in the storage (404) ─► backend /api/v1/files/object:
                                        access check, then X-Accel-Redirect + a URL signed for that file (15 min)
                                      ◄─ nginx proxies the bucket: same origin, Range, sandbox headers ◄──────────
         large downloads (redirect_downloads on, navigations, ≥ 100 MB, not HTML/SVG/XML): the backend answers a 302
         to a URL signed for the file (attachment or inline, its type) ─► the browser reads the bucket itself ─────►

browser  GET /iiif/2/<path%2Fimage.tiff>/... ─► nginx: who asks (/api/v1/files/authorize, the path) ─► Cantaloupe:
           delegates.rb: in /repository? FilesystemSource. Else HttpSource ─► backend:3001 /api/v1/files/image-server
           ?path=&expires=&signature= (HMAC with QABOARD_IMAGE_SERVER_SECRET) ─► 302 to a URL signed for the file
           and the method ─► Cantaloupe follows: HEAD, then ranged GETs of 2 MB ──────────────────────────────────────►
```

| Piece | Where |
|---|---|
| The `buckets` table: `scope` (a project, `group/`, `*`), `url` (`s3://bucket/prefix/`), `purposes` (`runs`, `artifacts`, `exports`), `options` (provider, region, endpoint, credentials kind, role, flags), `secret_encrypted`, `enabled`, `status` (the last test). `outputs.storage_url`, `ci_commits.storage_url` | `backend/models/Bucket.py`, `models/Output.py`, `models/CiCommit.py`, migrations `b8d0f2a4c6e9`, `3b861e145164` |
| Everything about a bucket: who may (`policy`), which endpoints (`check_endpoint`), settings (`clean_options`), clients and role credentials (`client_for`), signing (`sign_upload`, `sign_download`), files in parts (`start_parts`, `sign_parts`, `complete_parts`, `abort_parts`, `abort_uploads`, `parts_token`), the connection test (`check`), the policies owners copy (`iam_policy`, `trust_policy`), listing, deleting a run's prefix, save/enable/remove with audit events | `backend/buckets.py` |
| A run's files in a bucket, by their path under `/s/`: which run, which key (`find`), the file browser's listings (`merge_listing`), copies for the server's own readers (`local_copy`, a size-capped cache: files up to `QABOARD_BUCKET_CACHE_MAX_FILE_MB`, one download per file at a time, room made first) | `backend/bucket_files.py` |
| The API of Admin → Storage: list, preview (policies, no request leaves the server), test, save (tests first), enable/disable, remove; where a project's files go, for `qa doctor`; all buckets, for admins | `backend/api/project_storage.py` |
| Moving what the server kept while a run went on (log, series, media.jsonl, files of older clients) to its bucket once it ended: the queue is the runs' own state (`finished_at`, no `data.files_moved`), the worker's thread looks every 10 s at the last 2 days and every 6 h at everything; upload, check, unlink under the run's row lock and the file's `flock`; backoff per run; deletes wait for it (advisory lock); runs it can never move are marked (`files_moved.skipped`: `no_bucket`, cleared when a bucket is connected for their URL; `cant_remove`); no query on servers without buckets; a partial index (`ix_outputs_bucket_finished_at`, migration `5d0d16d08c54`) | `backend/bucket_moves.py`, `jobs/worker.py` (`files_loop`), `uploads._append` (refuses a file removed while it waited), `Output.set_status` (clears `files_moved`) |
| Runs: `storage_url` chosen when the run starts, the previous attempt's objects removed, the upload plan, files in parts (more URLs, complete, abort), big files from clients that don't plan passed on to the bucket (the measure when the run ends: the jobs worker's, after the move) | `backend/api/outputs.py` (`bucket_url_for`, `plan_upload`, `plan_upload_parts`, `complete_upload_parts`, `abort_upload_parts`, `upload_output_file`) |
| Reads: `/api/v1/files/object` (for nginx, and a 302 for others), listings, `readable_file` (pixel values, differences, videos) | `backend/api/files.py` |
| Large downloads straight from the bucket: which requests (`browser_redirect`: the bucket's `redirect_downloads`, `storage.bucket_redirect_min_mb`, `Sec-Fetch-Mode`/`Dest`, `?download`, the size from a HEAD, never `is_active_type`), URLs signed with `response-content-disposition` (`sign_download(disposition=)`); the dev relay follows `X-QABoard-Redirect: browser` | `backend/bucket_files.py`, `buckets.py`, `api/files.py` `object_location`, `settings.py`, `docs-media/demo/local-stack/fileserver.py` |
| The image server: a delegate script that picks the storage or HttpSource per image, the backend's route for it (`image_server_object`, signed requests, no user), the secret's checks; the properties (`HttpSource.*`), compose, the chart (a generated `QABOARD_IMAGE_SERVER_SECRET`), nginx refusing the route | `services/cantaloupe/delegates.rb`, `cantaloupe.properties`, `backend/image_server.py`, `backend/api/files.py` |
| Deletes: a run's objects with the run, soft deletes' `ignore`/`filter` applied to keys | `Output.delete_bucket_files` |
| Exports: a run's bucket files listed with the server's (one listing per run under the pattern's literal prefix, at most 100,000 objects, the glob matched on keys like `Path.glob`, the server's copy first), downloaded from a GET signed per file (as the user for copies, in their process: no credentials there), to a temporary name then renamed; copies even for links (`exported_as` in `0.export.csv`); crops read `local_copy` (never the whole file downloaded in the user's folder, which they may have swapped); the preview's count and bytes, a cap per export (`QABOARD_EXPORT_DOWNLOAD_MAX_MB`, 2 GB) and a deadline (200 s) since exports run in the request; problems grouped as step `download` | `backend/api/export_files.py` (`list_bucket`, `glob_match`, `download`, `fetch`), `export_to_folder.py`, `export_problems.py` |
| nginx: `error_page 404 = @qaboard_object` on files, `/__qaboard/object` (internal: proxies the signed URL without the user's headers), the CSP for proxied HTML, the `resolver` (in `snippets/qaboard-resolver.conf`, written by `configure.sh`, included by that location only); a missing file is a 404 also when the backend is down | `services/nginx/snippets/qaboard-files.conf`, `qaboard-files-server.conf`, `conf.d/qaboard-files.conf`, `configure.sh` |
| The client: asks for a plan before whole files, sends planned files with `http_client.put_to_storage` (no token, no cookies, no redirects), big ones in parts from its threads, shows what the storage said | `qaboard/upload.py` (`_plan`, `_put`, `_put_parts`, `FilePart`), `qaboard/http_client.py` |
| `qa doctor`: where the project's files go, and whether this machine reaches the bucket | `qaboard/doctor.py` `check_bucket` |
| The web app: a project's Admin → Storage, Admin → Storage → Buckets | `webapp/src/projectAdmin/` |
| Commits' artifacts in a bucket: where new ones go (`bucket_for_new_files`), what the server keeps (`server_keeps`), the plan (`POST .../artifacts/upload-plan`), files from older clients passed on, the listing with a signed GET per file (1 h; when the server and the bucket both have a file, the one of the manifest's size), the server's older copies removed when the manifest that lists the bucket's is sent (`remove_stale_server_copies`), never when files are only planned, `/s/` reads for older clients (`bucket_files.find_artifact`), deletes (`CiCommit._delete_bucket_files`), the check before batches (`artifacts_status(elsewhere=)`) | `backend/api/commit_artifacts.py`, `bucket_files.py`, `models/CiCommit.py`, `artifacts.py` |
| The client for artifacts: plans, sends to the bucket, downloads with `http_client.download_from_storage`; a cache of files by SHA-256 (`$QABOARD_ARTIFACTS_FILES`, `<$QABOARD_ARTIFACTS_CACHE>/files` in batches the server starts) | `qaboard/commit_artifacts.py`, `backend/artifacts.py` `cd_lines` |
| The admission point of every stored byte, for quotas (§6): returns "yes" today | `backend/quotas.py` |
| The dev server relays bucket files like nginx; `QABOARD_BUCKET_ENDPOINTS=http://127.0.0.1:5999 uv run scripts/dev.py up` with `moto_server -p 5999` tries it all locally | `docs-media/demo/local-stack/fileserver.py`, `scripts/dev.py` |
| Tests: the API, runs, reads, deletes and scopes on moto (`backend/integration_tests/test_buckets.py`); the uploader against the fake server, which plans and plays the bucket (`tests/test_upload.py`, `tests/test_active_run.py`); `qa doctor` (`tests/test_doctor.py`); the web app's page; the delegate script run with `ruby`, and its signature checked against the backend's (`tests/test_cantaloupe_config.py`) | |

> **Inputs** are a fourth purpose with other rules (read-only, several buckets per scope, named by URL):
> `docs/design/bucket-inputs.md`.

## 2. Decisions

| Question | Decision | Why |
|---|---|---|
| What goes to the bucket | **Every file of the run but its index while it runs; once it ended, all but what the server reads.** While it runs the server keeps `log.txt`, the manifests, `metrics.json`, `run.json` and the series (`buckets.INDEX_FILES`), nothing else. Once it ended, the jobs worker moves all but the manifests, `metrics.json` and `run.json` (`bucket_moves.KEPT_FILES`) to the bucket (below). Not a split by size: the first version kept files under 1 MiB on the server (`QABOARD_INLINE_MAX`, now 0 by default, kept for operators who want small files on their disk; not in the form) | One rule people can remember, and the server's disk doesn't grow with a project's small files (100k runs of 50 files of 200 KB are 1 TB). The index stays because the server reads it (comparisons, the gate, bit accuracy: `ingest-upload-sdk.md` §4.1) and because logs and series are appended to while runs go on: S3 objects can't grow |
| Moving files when runs end | **The jobs worker, from the runs' own state**: runs with a `storage_url`, ended (`finished_at`, indexed), without `data.files_moved`. Kept on the server: `KEPT_FILES`, what server code reads from an ended run's folder (`compare.read_manifest` for comparisons, the gate and bit accuracy; `Output.delete`; `get_output_manifest`; the storage scan and `import_runs`, which also read `run.json` and `metrics.json`), and files under `inline_max`. Everything else moves, whatever its name. Each file: uploaded (the storage checks a SHA-256 per request, unless `checksums: false`), its size checked with a HEAD, then unlinked under the run's row lock (still ended, same `finished_at`, not deleted) and the file's `flock` (an append in flight finishes first; one that comes after finds the inode unlinked and gets `409 offset_mismatch`, so the client sends the file whole), if its inode, size and date are still those sent. A run that becomes pending again (`Output.set_status`) loses `files_moved`, and moves again when it ends; objects sent for a run that started again or was deleted meanwhile are removed (if their ETag is still ours). Deletes take the same advisory lock | Not a job per run: the Jobs page stays admins', and nothing to lose between the run's end and a queue. Not in the request that ends the run: a 500 MB log takes a while. Not the client sending its log to the bucket at the end (what §5 item 12 first said): clients that are gone (runs failed for being silent) never would, and older clients don't. The worker's own thread: long maintenance jobs don't hold it up. Logs of soft-deleted runs stay in the bucket like on the server (soft deletes delete what the manifest lists); hard deletes remove the rest |
| Small files: pack them? | **No.** One object per file | Viewers, the file browser, deletes and HTML reports address files one by one; packs would need an index and ranged reads everywhere. Requests are cheap (S3: $5 per million PUTs); what costs is time, one request per file, the same as sending them to the server. `put_to_storage` reuses a connection per thread; more threads is the next lever (§5) |
| The largest file | Per bucket (`max_file_size`, in the form: 100 MiB to 1 TiB), 5 GiB unless owners choose more (`DEFAULT_MAX_FILE_SIZE`); the API takes up to `MAX_OBJECT_SIZE`, 5 TiB, S3's largest object. Bigger files are refused in the plan with a sentence for the person (`buckets.too_large_message`: it names who can raise the limit, owners for the project's own bucket, admins for a group's or everyone's), never stored on the server instead | Most huge files are mistakes (core dumps): owners opt in to more. The form stops at 1 TiB: a day to send at 100 Mbit/s, past what a run's file is meant to be |
| Big files | **Sent in parts** (S3's multipart uploads) from 100 MiB (`MULTIPART_MIN`): parts of 64 MiB, bigger when a file would need over 10,000 (whole MiB, all the same size but the last: R2 requires it). The server starts the upload in the plan (clients say `"parts": true`, else they get one URL, and files over 5 GiB are refused with "update qaboard"), signs 500 parts' URLs per answer (`PARTS_PER_PAGE`, and 1,000 per plan), and completes with the client's ETags | Parts go in parallel (the uploader's 4 threads) and are retried alone; one PUT stops at 5 GiB. Paging: signing takes ~0.3 ms per URL (measured with boto3), so 10,000 at once would take 3 s and 6 MB, and expire (1 h) before a 1 TB file is sent; the client asks for the next ones as it goes, and again for expired ones |
| Checking files sent in parts | **Signed part sizes, the storage's ETags, and the completed object's size** (`head_object`): a wrong size is deleted and refused. Not the file's SHA-256 | S3's checksums of multipart uploads are per part ("composite": a checksum of the parts' checksums, `-N`) or a CRC of the whole object (CRC32/CRC32C/CRC64NVME), never a SHA-256 of the whole file: the manifest's SHA-256 can't be checked by the storage. Per-part SHA-256 would need the client to hash each part before the server signs its URL (a request per part, or a second pass with the part size known beforehand), for a check that TLS already makes in transit; a file that changes while sent is sent again by the next sync (its size and date changed). Smaller files keep their signed SHA-256 |
| Which upload a request is about | **A token the server signs** (`parts_token`: HMAC of the run, key, upload id, size, part size): clients give it back with the upload id; the key comes from the run and `uploads.clean_path(path)`, never from the client. Nothing stored | Storages differ in what they check: moto completes an upload id whatever the key named. With the token, an upload id never completes or aborts another key's upload, and the size admitted by the plan (quotas, `max_file_size`) can't grow afterwards. Nothing in `Output.data`, which runs' heartbeats rewrite at the same time |
| Unfinished uploads | The client aborts what it gives up; `delete_prefix` (a run that starts again, deleted runs) aborts the prefix's unfinished uploads (`list_multipart_uploads`); owners are told to add a lifecycle rule for the rest | Their parts are billed but never listed. A crashed client leaves some: the lifecycle rule (AbortIncompleteMultipartUpload) is the backstop |
| Where a run says its bulk is | A new column, `outputs.storage_url`, next to `output_dir_override` (the index folder, unchanged) | Every reader of `Output.output_dir` keeps working. Only the readers of bulk files learned something |
| Which bucket reaches a `storage_url` | The most specific URL match **among the buckets whose scope covers the run's project** | A bucket connected for another project never serves this project's files, whatever URL it claims. Rows are unique per (scope, url): two projects can use buckets with the same name on different storages |
| A new table, or `storage_locations` | A new table. Locations stay "a URL prefix is mounted at this folder", managed by admins | Locations route everything a project uploads to a folder inside the storage roots; buckets hold credentials, have owners, and take bulk only. Both can apply to one project |
| How files get to the bucket | Presigned `PUT`, one per file, asked for in batches of 500 (`upload-plan`). The size (`Content-Length`) and the SHA-256 (`x-amz-checksum-sha256`) are signed headers | The bytes don't cross the server; clients hold no credentials; a URL can't be used to store something else or bigger. Not presigned POST: R2 has none. `checksums: false` for storages without them |
| Old clients | The server takes their big files and passes them on (`upload_file`), then removes its copy | Where files are must not depend on who sent them. No version handshake needed |
| How files are read | Through nginx, at the same URLs: `X-Accel-Redirect` to an internal location that proxies a short-lived signed URL | Same origin: no CORS to set on buckets (the first thing that goes wrong in other tools' setups), `Range` works, HTML is sandboxed like the storage's, access is checked by the same code, the browser never sees a signed URL. Cost: the bytes cross the proxy (the bucket's egress to the server, then the server's). Large downloads can skip it (next row) |
| Large downloads | **A 302 to a URL signed for the file** (15 min, `response-content-disposition`: `inline` for images, video and audio opened in a tab, else and with `?download` `attachment` with the file's name; `response-content-type` from the name, as when proxied), from the same `object_location` after the same access check, when all hold: the bucket's owners turned on `redirect_downloads`; the file is at least `storage.bucket_redirect_min_mb` (100 MB; 0: never), as a HEAD to the bucket says; a GET that is a navigation (`Sec-Fetch-Mode: navigate`, `Sec-Fetch-Dest` `document` or `empty`), or `?download` from a client that sends no `Sec-Fetch-Mode`; not HTML, SVG or XML. Everything else is proxied as before. `Referrer-Policy: no-referrer`, `Cache-Control: no-store` | What the proxy was for, kept where it matters: what pages fetch (`fetch()`, `<img>`/`<video crossOrigin>` read into canvases for pixel values and differences) would need CORS on the bucket, so navigations only, and no CORS setting is asked of owners; frames and active types keep the sandbox and CSP of our origin; `qa` sends its token in a header that `requests` keeps across hosts, and `curl` doesn't follow redirects, so clients that don't say what a request is for get one only when they ask (`?download`). Per bucket and off by default: the server reaching the storage doesn't prove that users' browsers do (private endpoints, firewalls), and the egress becomes the bucket's to the internet, on the owners' bill. A server setting on top: admins keep a say (0 turns it off) and set the size from which a visible signed URL is worth it. The size costs one HEAD, asked last, only for requests that pass the rest. Not the `qa` SDK (`run.local_path`) yet: it downloads through `/s/` with its token, proxied (§5) |
| Credentials | An access key (encrypted with `backend/encryption.py`, part of key rotation, never returned); or a role the server assumes (AWS), with an external id derived from the server's secret, the scope and the URL; or the server's own identity, for admins only | Roles are the cloud providers' recommendation and leave no long-lived key with us; keys are what on-prem storages and R2 have. The external id is ours and per scope: knowing a role's ARN isn't enough to have the server assume it for another project (confused deputy). The server's own identity would let an owner read whatever it reads |
| Where the settings live | The boundary in the server's environment (`QABOARD_PROJECT_BUCKETS`, `QABOARD_BUCKET_ENDPOINTS`); the routing in the database, changed by owners | Same rule as storage roots and locations: a stolen session must not move the boundary. Owners type no endpoint: they choose among the listed ones |
| qaboard.yaml | **No key for buckets** | Whoever can push a commit would move where a project's files go, and the file can't hold a secret. Admins who script use the API |
| Saving | Always after the test passes; the test does what `qa` and the server will do (a signed PUT with checksum, a ranged GET, a list, an upload in parts started, listed and aborted, a delete) | A bucket that is saved works. Each step that fails says what to fix. No part is sent in the test: real storages take parts of 5 MiB at least, and sending is what the PUT step checks |
| Changing bucket | The bucket and prefix of a row never change. A new row takes the new runs (`enabled`, one per scope and purpose); the old one stays to read its runs. Removing a row with runs or commits' artifacts needs `force` | Runs store URLs: nothing is stranded, nothing is copied |
| What a bucket is for | `purposes`, a JSONB list on the row: `["runs"]` (the default, and every row from before), `["artifacts"]`, `["exports"]` (exports people ask for, `api/export_bucket.py`, `docs/no-shared-storage-audit.md` §3), or several. Lookups for new files take the most specific enabled bucket of the scope for that purpose; reads (`of_url`) ignore purposes. Saving or enabling a row takes its purposes from the scope's other enabled rows: they keep the rest, and are disabled when nothing is left | Artifacts and runs' files want different policies (§5 item 3). A list on the same row keeps one form, one test, one secret for "both". A runs bucket never moves artifacts by surprise. Reads ignore purposes: a row that stops taking artifacts still serves those it has |
| Which artifacts go to the bucket | All but what the server reads: every `qaboard.yaml`/`qatools.yaml`, `**/manifests/*.json`, the files the commit's `inputs.batches` match (same resolution as `api/tuning.py`: `location_from_spec`, globs per folder) and `project.entrypoint`; and files under the bucket's `inline_max`. No size rule of its own | Telling them apart is reliable: the server reads exactly these, found from the commit's qaboard.yaml that `qa save-artifacts` sends before the files. Runs' code (`.envrc`, `qa/`) is read by batches only, after they fetch |
| Where a commit's artifacts are | `ci_commits.storage_url`, set by the server the first time a file of the commit goes to a bucket, never changed after. Files on the server win over the bucket's (the server's older copy of a file planned to the bucket is removed) | Like runs: changing the artifacts bucket strands nothing. A commit can have files in both (saved before the bucket, then again): the listing merges them |
| Fetching artifacts | The listing gives a GET URL signed for each file in the bucket, for an hour (a batch downloads them all when it starts, slow links included); `qa fetch-artifacts` downloads them with no token and checks the SHA-256 the manifest lists. Older clients download `/s/<path>`: nginx's fallback finds the commit (`find_artifact`) | No proxy in the way for the bulk; the token never reaches the bucket |
| A cache that lasts | Files by SHA-256 in `$QABOARD_ARTIFACTS_FILES` (batches: `<$QABOARD_ARTIFACTS_CACHE>/files` when the machine sets that); each batch still gets its own copy in a temporary folder, **copied** (checked while copying) from the cache | Runs write in their batch's copy (`ingest-upload-sdk.md` §1): a shared bundle, or hardlinks, would let a run change what the next batch runs. Copies cost local disk I/O, not downloads |
| Deleting | Runs' objects are deleted with the runs; `delete: false` leaves that to the bucket's lifecycle rules (and removes `s3:DeleteObject` from the policy). A run that starts again removes its previous attempt's objects | Owners choose whether we may delete. Failures never block deleting the run (`data.bucket_left` says why) |
| The library | boto3 | `ingest-upload-sdk.md` §4.4 named OpenDAL or obstore. For S3 only, boto3 has what we need that they don't make simple: STS role assumption, signing arbitrary headers into a URL, and moto to test against. `buckets.py` keeps to a few calls (sign, put, get, head, list, delete): GCS and Azure with their own APIs would be another implementation of them |
| Self-hosted S3 for tests | moto, in process and as a server | CI needs no service. Not a quickstart default: the quickstart keeps the server's storage |

## 3. Threat model

| Threat | What stops it |
|---|---|
| The server is made to send requests to an internal address (SSRF), through an endpoint | Owners can't type endpoints: AWS's are computed from a validated region, others come from `QABOARD_BUCKET_ENDPOINTS`. With `*`, only HTTPS hosts that resolve to public addresses, IPv6 forms that carry a private IPv4 address and NAT64 prefixes refused: checked when saved, and again at each connection (`buckets.address_checks`, December 2026), since a host can resolve elsewhere later (DNS rebinding) and with virtual addressing the bucket's name is in the host. The backend and the jobs worker: boto3's connection pools and the `requests` sessions of signed URLs (the connection test; exports to folders, zips and the exports' bucket: `export_files.stream_remote`) check the address they connect to (`outbound.py`, the webhooks' checks, public only whatever `actions.webhooks_private_networks` says), and follow no redirect. nginx: the backend gives it the address it checked, with the signed host for `Host` and SNI (`proxy_target`). The image server: the backend reads the file for it (`api/files.py` `relay_object`). Endpoints admins listed and AWS's are trusted wherever they resolve; an endpoint removed from the list gets the checks of `*` |
| nginx is made to proxy somewhere | The URL comes from the backend only (`$upstream_http_x_qaboard_object_url`, in an `internal` location); clients can't set it. The bucket can't either: its answer's `X-Accel-*` headers are ignored (`proxy_ignore_headers`; without it, an `X-Accel-Redirect` from the bucket came back to the same location with a URL of the bucket's choice, and nginx returned what internal addresses answered: found in review, December 2026, checked on nginx 1.24). Its redirects are a 404, and its `Content-Type`, `Location`, `Refresh`, `Clear-Site-Data`, `Link`, `Content-Disposition` and cookies never reach the browser: the type is the one the backend derives from the file's name |
| The user's session or token leaks to the bucket | The proxy location sends no request headers but Range and conditionals; `put_to_storage` sends no token, no cookies, follows no redirect |
| Someone on the network answers for the bucket (a URL, then the file, to whoever impersonates the storage) | TLS, verified everywhere for the host the URL was signed for: boto3 and the `requests` of signed URLs with `buckets.ca_bundle()`, nginx with `snippets/qaboard-bucket-tls.conf` (`proxy_ssl_verify`, written by `services/nginx/bucket-cas.sh`, December 2026; before, nginx didn't verify). The same CAs on both: the system's and `QABOARD_BUCKET_CA_FILE`'s. Without any, nginx reads no bucket. The image server trusts its JVM's CAs |
| A signed URL leaks | It reads one object for 15 minutes, or writes one object of one size and hash for an hour. Never logged (clients log the host only; nginx's access log has no query strings and is off for files), but nginx's error log names the URL when the bucket fails (`upstream: "https://..."`, e.g. a refused certificate: `docs/todo/storage.md`). With large downloads straight from the bucket, the person who may read the file sees its URL (address bar, history, network panel) and can pass it on for those minutes: what they could do with the file itself. Never for active types: an HTML file on the bucket's origin would run outside our sandbox |
| A project reads another's files by naming its bucket or key | Keys are built by the server from the run's folder (`uploads.run_dir`), never from client text; buckets are looked up per project scope; plans and reads go through the same token and access checks as files on the server |
| An owner makes the server use credentials it shouldn't | The server's own identity is for admins; roles need our external id in their trust policy |
| A secret key is read back | Never serialized; encrypted at rest with a key that isn't in the database; audit events record that it changed, not its value |
| A client stores something else than what it declared | Size and SHA-256 are signed; for files in parts each part's size, then the whole's size is checked, and the upload is bound to the run, key and size (`parts_token`). Content type is forced to `application/octet-stream` at upload and derived from the file's name when served, with `nosniff` and the HTML sandbox |
| A run fills the bucket | The owner's bill, by the owner's choice; quotas (§6) are where limits will go. The server's own storage only receives files under `inline_max` and the index |
| The bucket's owner changes objects behind us | They can: it is their storage. Manifests (on the server) still say what the run produced; the SHA-256 of a file read back can be checked against them |
| The image server's requests have no user: someone reads any bucket image by asking the backend like it does | They need a signature made with `QABOARD_IMAGE_SERVER_SECRET` (HMAC-SHA256 of the path and an expiry, at most 1 h), which only the image server and the backend have; without it set, the backend refuses them all. nginx doesn't serve that route (404), and checks the person on `/iiif/` before the image server is asked, from the path, wherever the file is. The secret is never sent: Cantaloupe logs what its delegate returns (TRACE) and the URLs it asks (DEBUG), so they hold only a signature for one file, for 15 minutes. HttpSource follows the redirect to the bucket without the request's headers (OkHttp drops `Authorization` across hosts; we send none). It follows any further redirect the bucket's endpoint sends (Cantaloupe 5.0.8 builds its OkHttp client with `followRedirects(true)`, no setting turns it off), and looks hosts up itself: so it is only sent to Amazon S3 and endpoints admins listed. Buckets on endpoints `*` allows are read by the backend for it (`relay_object`: HEAD and ranged GETs answered like the bucket, through the checked client), at the cost of their bytes crossing the backend. **Known limit**: a listed endpoint that redirects elsewhere is followed (`docs/todo/storage.md`) |

## 4. What other tools do, and what we took
From their public documentation, as read in November 2026.

- **Weights & Biases (BYOB)**: a bucket per instance or per team, set when the team is created and not changed after;
  access by cross-account bucket policy (AWS), with a KMS key policy; clients upload and download with presigned
  URLs; the bucket needs a CORS policy for the web app's origin. *Taken*: presigned transfers, scopes (instance,
  team, here also project), "test before you save". *Changed*: buckets can be replaced without losing runs; no CORS,
  since reads are proxied; the policy is generated for the owner's bucket and prefix instead of a template to edit.
- **MLflow**: the artifact root is a URI per experiment; clients need the cloud credentials themselves, or go
  through the tracking server's proxy. *Avoided*: credentials on every client; all bytes through the server.
- **Hugging Face, Comet, Neptune, ClearML**: storage per organization or per upload, with access keys entered in
  settings or held by clients. *Taken*: nothing new.
- **Cloud providers' guidance**: roles with an external id for third parties (AWS's confused deputy note), short
  lifetimes for signed URLs, least-privilege policies scoped to a prefix, checksums on upload, no public buckets.
  All applied.

## 5. What is left
Sizes as in `ingest-upload-sdk.md` §3: [S] an hour, [M] a day, [L] more. In order of what blocks users first.

**For a cloud instance** (the operator's disk stays small whatever projects do), the path was items 1, 3 and 12,
all done: the image server reads buckets, artifacts go to buckets, finished runs' logs move there. What stays on
the server per run is a few KB (metrics, run.json, the manifests), next to the database, plus the logs of the runs
in progress: a small volume, like PostgreSQL's. Going further, to no volume at all, means every reader of `Output.output_dir` (manifests, deletes,
exports, the file browser, heartbeats' logs) goes through an object store, and live logs are buffered somewhere
they can be appended to: [L+], not planned until that small volume is a problem.

1. **The image server reads buckets** (done, December 2026): Cantaloupe's delegate script (`delegates.rb`) keeps
   FilesystemSource for what is in `/repository`, and gives HttpSource the backend's
   `/api/v1/files/image-server`, signed with a secret the two share; the backend redirects to a URL signed for the
   file and the method. Chosen over the delegate fetching a signed URL itself: HttpSource sends HEAD then ranged GETs
   and its content length comes from the HEAD (with `send_head_request: false` it is the first range's), and S3 signs
   per method; redirects give each request its own. Chosen over reading `/s/` through nginx: no change to
   `check_read_access`, and nginx keeps checking people only. Run for real with Cantaloupe 5.0.8 on moto
   (`docs/todo/storage.md`). Left: chunks cost a backend request each (2 MB chunks; a `proxy_cache`-like reuse of the
   signed URL per image would cut them), image servers other than ours (raw formats at some sites) don't read
   buckets, and real S3, R2 and MinIO weren't tried.
2. ~~**Files over 5 GB**~~: done, sent in parts (§2 "Big files"). What is left: resuming a file's parts after the
   process restarts (`list_parts`, and the plan remembered by the client) [M]; per-part SHA-256 if a storage's
   checksums matter more than a request per part [M]; sending parts of several files at once (today one file in
   parts at a time, its parts in parallel) [S]; trying it on real S3, R2 and MinIO (`docs/todo/storage.md`) [S]. Files of
   the server's own (old clients) still go through `QABOARD_UPLOAD_MAX_FILE_MB`, then boto3's managed transfer.
3. **Commit artifacts** (`qa save-artifacts`): **done** (2026-12, §1, §2), as planned below. What's left: the
   server lists the tests of projects with their own `iter_inputs` in its copy of the artifacts, which lacks the
   bucket's files (docs/todo/storage.md); the cache of files by SHA-256 is never cleaned by QA-Board; the form's "largest
   file" and `delete` are per bucket, so a bucket for both shares them; moto checks neither signatures nor signed
   headers, so the tests can't show that the storage refuses another size or hash (the runs' tests have the same
   limit); the generated policy is the same for both purposes (the open question below).
   **The plan, as built.** Artifacts and runs' files want different policies: artifacts are small in
   number, read by every batch of their commit, and must outlive the runs (tuning a commit months later needs its
   binaries); runs' files are many, read by people, and are what retention rules delete first. Sites we've seen need
   several policies. So a bucket row gets a **purpose** (`runs`, `artifacts`, or both: today's rows are `runs`), and
   the lookup becomes "the most specific enabled bucket of the scope *for that purpose*": a project can connect one
   bucket for both, or a second one for artifacts with its own lifecycle rules, credentials, `delete` flag and
   largest file. Same table, same form (a choice of what the bucket is for), same test; `enabled` is one per scope
   and purpose. A project with only a `runs` bucket keeps its artifacts on the server, as now, until its owners say
   otherwise: connecting a runs bucket must never move artifacts by surprise. Commits store where their artifacts
   are (a `storage_url` on the commit, like runs'), so changing the artifacts bucket strands nothing either.
   Open: whether the generated policy for an artifacts bucket should leave out `s3:DeleteObject` by default.
4. **Thumbnails and derived data** for bucket images go through `local_copy` (a download per image, cached) [S-M
   to measure]: fine for pixel readouts, slow for a page of thumbnails of huge images.
5. ~~**A 302 for large downloads**~~: done (December 2026, §2 "Large downloads"), opt-in per bucket, without CORS:
   navigations only. Left: what the viewers read (videos played in the web app, big images, logs) still crosses the
   proxy, and would need CORS on the bucket (`<video crossOrigin>`, `fetch`) or a viewer that plays without reading
   pixels [M]; `qa`'s `run.local_path()` and `qa` downloads under `/s/` could ask `/api/v1/files/object?path=` for
   the signed URL and download it with `download_from_storage` (no token) [S]; exports run on the server and
   download there by design; a link opened after 15 minutes in a tab that stayed open fails (the URL expired:
   opening the file again from QA-Board signs a new one), and a video opened in a tab can't seek past that; tried on
   moto only (which honours `response-content-disposition`), not on real S3, R2 or MinIO, nor through real nginx.
6. **Exports, the storage scan and usage pages** [M]: exports are **done** (December 2026, §1): bucket files are
   listed with the server's and downloaded, copies even for links, as the user for copies (a URL signed for one
   file goes to the user's process, never the keys), with crops from `local_copy`. A run whose bucket isn't
   connected or can't be listed keeps a note (`in_bucket_note`). Left for exports: they run in the request, so
   downloads are capped (2 GB, `QABOARD_EXPORT_DOWNLOAD_MAX_MB`) and stop after 200 s; a background export (a job in
   `jobs/` that writes the files and its report, the dialog polling it, the same `execute` run by the worker with the
   user's identity for `as_user`) would lift both [M]. Downloads are one stream per file, one file at a time
   (boto3's ranged parallel transfer isn't available to the user's process, which has no credentials); an export
   again into its folder downloads again; above 100,000 objects in a run's prefix the rest isn't considered (a note
   says so). Left besides exports: the storage scan doesn't see bucket files, and storage usage shows `data.storage`
   (what the client measured, all files) without splitting the server's bytes from the bucket's
   (`data.storage_bucket` is recorded for it).
7. **GCS and Azure with their own APIs** [L each]: workload identity federation, signed URLs (V4) and SAS. Today
   only GCS's S3-compatible access with HMAC keys.
8. **Server-side encryption options** (SSE-KMS key id per bucket) [S]: buckets' default encryption already applies;
   a per-bucket key needs the header signed in uploads and `kms:GenerateDataKey`/`Decrypt` in the policy.
9. **Moving existing runs** into or between buckets [M]: a job that copies and then sets `storage_url`.
10. **Re-testing buckets in the background** [S]: a daily job that runs `buckets.test` and tells owners before
    runs fail; a metric for bucket errors in `monitoring.py`.
12. ~~**Logs stay on the server after runs end**~~: done (December 2026, §2 "Moving files when runs end"): the jobs
    worker moves them, not the client. Run for real on moto with `start_run()` and `qa upload`: the log, its ranges
    and its tail the same bytes before and after. Left: the backoff is per worker and in memory; a big log moves
    after the run, in parts (boto3's managed transfer), which may take a minute; files under `inline_max` stay; the server's own readers that opened a
    file just before it moved (`readable_file`) can fail once; the move isn't shown in the web app (only
    `data.files_moved`); real S3, R2 and MinIO weren't tried (moto checks no signature).
13. **More uploads at once** [S]: 4 threads per run, as for the server. Buckets take far more: measure, then raise
    it for planned files.
11. **The proxy caches nothing**: every read of a bucket file asks the backend and the bucket. An `proxy_cache` keyed
    by path and credentials, like the image server's access checks, if it shows in latency [M].

## 6. Quotas
Built: `storage-quotas.md`. Limits per project, group, user and user in a project, in two places: what the server
provides, and the bucket a project connected itself (its owners' limits). Decided there, of what this section asked:
deleted runs' leftovers count; per-user quotas count runs by the account that sent them (`data.submitted_by`); a
group's quota is a cap on the sum of its projects; shared-storage projects are only shown over.
