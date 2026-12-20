# A server without a shared storage: what still assumes one

Status: audit, December 2026, before a hosted (cloud) instance. Features and capabilities only: this is not a
security review. Sizes as in `docs/design/ingest-upload-sdk.md` §3: [S] an hour, [M] a day, [L] more.

The cloud instance this audit assumes: `storage.shared_folders` off, `QABOARD_TUNING_RUNNER` unset (the server runs
no project code), projects send their files (`storage: upload`) or connect a bucket, batches run on the teams' own
machines with `qa agent`. People reach QA-Board over HTTPS only: no path the server sees means anything to them.

## 1. Summary
**The main loop already works without a shared storage**: runs send their files (uploads, buckets), the viewers,
the file browser, `qa restore`, `qa fetch-artifacts`, `run.local_path()` and `qa mcp` read over HTTP, and batches
started from the web app go to agents (`docs/design/batch-agents.md`). What is left falls in five groups:

1. **Exports** are the one feature that cannot work at all: the server writes a folder on its disk, in the request,
   and answers with its path (§3).
2. **Paths shown to people**: "Copy directory/path" buttons all over the web app copy Linux paths that nobody can
   open. Only their Windows half is gated (on `path_mappings`).
3. **Inputs live on the teams' storage**: the server never reads them. The Inputs tab hides inputs "out of the
   server's reach" by default, so on a cloud server it hides almost all of them; the Run Tests / Tuning form lists a
   batch's tests by globbing the inputs database on the server's disk, and finds nothing.
4. **SDK and CLI leftovers that use the server's path as if it were local**, some silently: `Run.log_artifact`,
   `Run.series`, `Run.output_dir`, `qa batch --action-on-existing=assert-exists`.
5. **Storage administration that walks disks**: the storage scan, untracked folders, data folders, the folder
   column of Storage usage, the quota help's `du` commands.

**No capability tells clients "people can't open the server's folders".** `storage.shared_folders` exists on the
server, but `/api/v1/config` doesn't send it: the web app and `qa doctor` can't adapt (§4).

The bring-your-own-bucket design (`docs/design/bring-your-own-bucket.md` §5 item 6) has the only designed piece for
exports: a background export job, to lift the 2 GB / 200 s limits of exports that run in the request. Zips
downloaded at once, archives prepared by that job with a link sent by email, exports to the project's bucket and
exports run by an agent on a team's machine are built (§3), on the same record.

> **December 2026**: inputs the server must read go in a bucket connected for inputs (`database: s3://bucket/folder`,
> `docs/design/bucket-inputs.md`): thumbnails, the viewers' "vs input", "Check files" and the tests of a batch then
> work without a shared storage. Inputs that stay on the teams' disks keep the behaviour below, and the web app now
> says when it shows a preview instead of the file.

## 2. Inventory

### Exports
| Feature | What it assumes | On a cloud server today | Proposal |
|---|---|---|---|
| Export dialog, "A new folder" / "A folder I choose" (`webapp/src/plugins/ExportDialog.jsx`, `POST /api/v1/exports`, `backend/api/export_files.py`) | The server writes links or copies into a folder on its storage, in the request; people open that folder on a share (the answer gives a Linux and a Windows path) | The default folder (next to the commit's runs) is in the upload root, which exports refuse; with `storage.exports_root` set, the export succeeds into a folder nobody can open. The dialog is always offered; its placeholder says "path on the shared storage" | §3 |
| Legacy export (`LegacyExportPlugin.jsx`, deprecated `/api/v1/export`, `api/export_to_folder.py`) | Same | Same | Hide when there are no shared paths; remove with the deprecation |
| Windows names and path lengths in exports (`linux_to_windows`, 260 characters) | People open exports from Windows through the site's mappings | Meaningless | Keep the names rule (archives are opened on Windows too), drop the path-length check when there are no shared paths |

### Paths shown or asked for in the web app
| Feature | Where | Proposal |
|---|---|---|
| Copy output directory, the reference's, the artifacts' and commit's directory, "Copy directory" on commit rows, "Copy path" on Parameters | `components/tags.jsx`, `CommitNavbar.jsx`, `CommitRow.jsx`, `Parameters.jsx`, `components/logs/DirectoryActions.jsx` | Without shared paths: hide them; offer "Copy link" and a snippet that works anywhere (`qa restore <url>`, `qaboard.runs(url)[0].local_path()`) [S] |
| File browser: "Copy path", `c`/`w` shortcuts, the "Win" column, a path editor that takes `/mnt/...` or `\\server\share` | `files/FileBrowser.jsx` | Hide the path parts; the editor takes URLs only [S] |
| "Open in WebCDE" (a desktop app at localhost, Windows working folder) | `components/tags.jsx` | Hide [S] |
| Inputs: "Copy path(s)", database and input path in the run menu, the batches editor's database path | `inputs/CopyPaths.jsx`, `RunInfoMenu.jsx`, `tuning/BatchesEditor.jsx` | These are the team's own paths, not the server's: keep them |
| Storage usage: the folder column, "Paste a folder from a quota alert", the quota help's `du` commands | `storage/StoragePage.jsx`, `storage/QuotaHelp.jsx` | Speak in projects, commits and runs; no shell commands [S-M] |
| Admin: data folders, storage locations, `scan_storage` roots | `admin/DataFolders.jsx`, `StorageLocations.jsx`, `JobForm.jsx` | Operators' tools, not tenants': fine on a cloud instance we operate |

### Inputs
| Feature | What it assumes | Proposal |
|---|---|---|
| Inputs tab's "out of reach" filter, hiding by default (`backend/input_catalog.py` `InputFilters.reach`, `input_files.unreachable_folders`) | Inputs the server can't read are the exception | Without shared paths, default to `show` and drop the filter: nothing is in reach, and that's normal [S] |
| Thumbnails, `/inputs/<id>/file`, "Check files" | The server reads the inputs | Previews sent by runs (`inputs.previews`) are the only source; hide "Check files" and the raw file link [S] |
| The tests of a batch in Run Tests / Tuning (`api/tuning.py` `get_group`: `iter_inputs` globbing the database on the server) | The inputs database is mounted on the server | Lists nothing and warns "can't see the database". Batches still run (agents expand them from their checkout): what's lost is the form's preview. Options: list from the input catalog (what runs reported), or have agents send the list [M] |
| Moving input data | — | Not QA-Board's job on a cloud instance: the teams' compute sits next to their data |

### `qa` and the SDK
| Feature | What it assumes | Proposal |
|---|---|---|
| `Run.log_artifact()` (`qaboard/results.py`) | Writes into the run's folder on the shared storage | Fails or writes nowhere useful. Needs a way to add files to an ended run over HTTP (the server only takes files of running runs) [M] |
| `Run.series()` | Reads `series.jsonl` from the server's path | **Silently empty**. Read it through `local_path()` [S] |
| `Run.output_dir`, `qa runs --json` | The server's path, shown as a local one | `None` (or a URL) when it isn't mounted here; `local_path()` is the way [S] |
| `qa batch --action-on-existing=assert-exists` | `RunContext.from_api_output` sets the server's path | Later steps and `--list-output-dirs` get a folder that doesn't exist [S] |
| `qa check-bit-accuracy` | Manifests come over HTTP already; `QA_BITACCURACY_CMP` (comparing contents) is refused | Download the differing files with `local_path()` [S-M] |
| `qa optimize`'s study (Optuna journal in the commit's outputs) | Resumed from the shared storage | Only agents send it to the server; standalone runs can't resume elsewhere [S] |
| `storage: <path>` refused (`no_shared_storage`) | — | Done: in `STORAGE_REFUSALS` (`qaboard/conventions.py`), `qa run`, `qa batch` and `start_run()` say it with the fix (`storage_fix`), and CI fails |
| `qa doctor` | — | Done: an error before any run when the project names a folder and `/api/v1/config` says `storage.shared_folders` is off |
| LSF, Celery, Dask, Jenkins (Windows) runners | Workers share a filesystem with the machine that submits | The team's own infrastructure, not the server's: fine behind `qa agent` or CI |

### Server
| Feature | What it assumes | On a cloud server |
|---|---|---|
| Batches the server starts (local, Celery, LSF, Kubernetes), redo | Compute and storage next to the server | Off (`QABOARD_TUNING_RUNNER` unset); the web app already explains it (`batches` in `/api/v1/config`) and agents take them |
| Restoring artifacts from the source code (`git worktree` + `qa save-artifacts` on the server) | Runs code, writes to the storage | Off (`actions.restore_artifacts`); artifacts in buckets aren't handled anyway |
| Git clones (`qaboard_data_git_dir`: qaboard.yaml from the reference branch, branches, milestones kept by cleanups) | The git hosts are reachable | Not storage, but the same kind of on-site assumption: a team's GitLab behind its firewall is out of reach. Ask agents, or the CI's `qa`, to send what we read from git [M-L] |
| Storage scan, untracked folders, `import_runs` | Walks the storage | Upload root only; buckets aren't scanned. Operator tool |
| Storage usage's `folder` | People find runs in folders | Show project/commit/run instead [S] |
| Image server on buckets | `QABOARD_IMAGE_SERVER_SECRET` set | A deployment checklist item |
| CI and webhooks on the site's network (`recreate_artifacts`) | Private hosts are reachable | `actions.webhooks_private_networks` off |

## 3. Exports
What exports give people today, and should keep: one place with the files of many runs, named so they can be
compared side by side (`qaboard/export_names.py`, shared with the web app), crops of image regions, `0.export.csv`
saying where each file came from, links back to QA-Board. What can't survive a cloud server: **links** (free on a
shared storage, they are what made exports instant) and a folder people open on a share.

**First, separate the plan from who executes it.** `make_plan` already computes what to write: names, crops, the
report. `execute` writes it to a folder. Executors, each a destination people choose in the dialog:

| Destination | How | Cloud | On-prem | Size |
|---|---|---|---|---|
| A folder on the shared storage | Today's `execute` | — | yes | built |
| **A zip, downloaded now** | **Built** (December 2026): the same plan, streamed as a zip (`backend/zip_stream.py`, `ZipWriter` in `api/export_zip.py`, next to `FolderWriter` in `api/export_files.py`) in the answer to the dialog's form POST, nothing kept on the server; the existing caps (2 GB, `MAX_RUNS`, `MAX_CROPS`), refused before streaming; folder exports refused without shared paths (`no_shared_paths`) | yes | yes | built |
| **An archive, ready later** | **Built** (December 2026): zips over `storage.export_link_from_mb` (200 MB) are written by the `export` job (`jobs/export.py`, `backend/export_jobs.py`, `export_destinations/archive.py`) into `<exports_root or upload root>/.archives/<key>/<name>.zip`; the dialog polls `GET /api/v1/exports/<id>`; when it's ready, an email (`notifications/exports.py`) with its Download link, which signs people in first. Kept `storage.export_link_days` (7), then deleted by the worker's hourly housekeeping (a `delete_exports` job by `retention`); listed in Storage usage → Exports with its state and a Download button. Not counted in quotas, like folder exports (`storage-quotas.md` §6). Same cap as a zip downloaded at once (2 GB), no time limit. In the app: the dialog follows it, and a toast says when the exports asked for in the tab end (`webapp/src/export/watched.jsx`), also without emails | yes | yes | built |
| **A project's bucket** | **Built** (December 2026): buckets have a third purpose, `exports` (`buckets.PURPOSES`), connected and tested by the project's owners like the others (Admin → Storage); the dialog offers "The project's bucket" when `/api/v1/project/storage/destination` says `exports`. The `export` job writes the same plan (`BucketWriter`, `ProjectBucket` in `api/export_bucket.py`) under `<bucket's URL>exports/<user>/<date>-<name>-<id>/`: files of buckets copied inside the storage when the credentials for exports are the runs' (`same_storage`, CopyObject in parts), else downloaded from a signed URL and sent as they come (in parts); the server's files and crops sent from the server. No size cap (no deadline, no disk). The email, the dialog and Storage usage show the `s3://` URL, `aws s3 sync ...` and the AWS console's link. Not expired by QA-Board (the bucket's lifecycle rules); deleting it deletes the prefix (`delete_exports` → `ProjectBucket.delete`), unless the bucket's owners turned deletes off | yes | yes | built |
| **A folder on the team's machines** | **Built** (December 2026) for agents: `qa agent run --export-to NAME=FOLDER` advertises its folders in its claims (`export_roots`); the dialog's "A team machine" creates an `agent` export (`backend/export_agents.py`) that waits for that agent, which claims it in the same `/api/v1/agents/claim` (`kind: "export"`), gets a token of who asked confined to that export's plan, files and report (`api/export_agents.py`, `actor.EXPORT_TOKEN_ENDPOINTS`), and writes a new folder `FOLDER/<user>/<project>/<date>-<name>` (`qaboard/export_agent.py`). Files come from the server (crops made there) or straight from the project's bucket (signed URLs). Not counted on the server, deleting forgets it. **Not built: `qa export <url> --to <folder>`**: the same client with the person's token would need the plan and file endpoints to accept people's tokens for their own exports, or a preview endpoint with the files' URLs | yes | yes | agents built; `qa export` [S-M] |

**Which a server offers: decided** (December 2026, the product's owner): *on prem with a shared storage, only folders,
since they're the best (Windows paths allowed, good by default); in the cloud without a storage, email/download.*
So a server offers, with nothing set: folders where people open its storage (`storage.shared_paths`): "A new
folder" by default, Windows-compatible names on, and "A folder I choose" taking Windows paths (drive letters,
`\\server\share`, either slash, any case, the quotes of Explorer's "Copy as path", `api/export_files.py`
`chosen_folder` with `qaboard/compat.py` `mapped_to_linux`; a share the server doesn't map is refused with the
shares it knows, `unknown_windows_share`). Elsewhere zips: downloaded at once, or prepared and emailed as a link above
`storage.export_link_from_mb`. **The project's bucket and team machines are opt-in**: their code stays, offered only
when admins list them in `storage.export_destinations` (empty: automatic; else among `folder`, `zip`, `bucket`,
`agent`; never folders without shared paths). `export_destinations.offered()` decides, `/api/v1/config` sends it
(`exports.destinations`, see §4), the dialog shows only that (one kind: nothing to choose, or new folder vs folder I
choose), and every endpoint that makes an export refuses the rest (`export_destination_off`).

The last row is also the answer for on-prem servers that can't write where people ask (the server's container
doesn't see the destination): the agent runs where the destination is. The queue is the `exports` table itself
(`state = queued`, `destination = agent`), not batch requests; the server plans the export again when the agent asks,
as who asked, and serves each file (its bytes, a signed URL for bucket files, or a crop it makes).

### The record of exports made later (built with the archives)
One table for every export, `exports` (`models/Export.py`): folders since they're tracked, and exports made later.
What each destination keeps in its columns:

| Column | Folder | Archive (built) | Bucket (built) | Agent (built) |
|---|---|---|---|---|
| `destination` | `folder` (the default: rows from before) | `archive` | `bucket` | `agent` |
| `path` | the folder | `<archives root>/<key>/<name>.zip` | `s3://<bucket>/<prefix>/exports/<user>/<project>/<date>-<name>-<key[:8]>/`: which bucket (`buckets.of_url`) | `agent:<agent>:<root>/<folder>` (unique: the folder ends with the key) |
| `state` | NULL (done once listed) | `queued` → `running` → `done` / `failed` | same | `queued` (waits for an agent to claim it) → `running` → `done` / `failed` |
| `request` | NULL | the request as the dialog sent it: the job reads it again with `read_request`, as who asked | same | same, planned again when the agent asks for the plan and the report |
| `job_id` | NULL | the `export` job (the jobs queue: lanes, cancel, admin pages) | same | NULL: agents claim, not the worker |
| `expires_at` | NULL | set when done: `storage.export_link_days`; failed exports of every destination too | none (the bucket's lifecycle rules decide) | none |
| `message` | NULL | why it failed, or what's missing in it | same | same |
| `bytes`, `files` | measured | the zip's size and file count | what was written | `bytes` NULL (not on the server: `data.agent_bytes`), `files` as the agent reports |
| `data` | name, exports, owners | + `filename`, `nb_files`, `nb_done`, `nb_failed`, `emailed`, `user_id` | + `bucket` (its URL) | + `agent`, `root`, `folder`, `claim` {id, token_id, at, reported_at}, `agent_path`, `agent_bytes` |

**States**: `queued` (asked; the job, or an agent, takes it), `running` (`data.nb_done` of `data.nb_files` written,
saved every 2 s), `done`, `failed` (`message`). A cancelled job fails its export; a worker that stops (a deploy) puts it
back in `queued`, and the job starts it again. Exports still `queued`/`running` whose job ended are failed by the
hourly housekeeping. Who asked gets one email when it's done or failed, if the server sends emails.

**Who sees, downloads, deletes**: who asked (`created_by`) and admins, in projects they can still read. Others get a
404. The job plans the export again as who asked (`as_requester`): access is checked when they ask and when it's made.
Storage usage → Exports lists them with the others, for the same people (`exports_query`); deleting one is the same
`delete_exports` job as for folders (what the destination's `delete(export)` deletes: the folder, the zip's folder, a
bucket's prefix when its owners let QA-Board delete there; nothing for an agent's export, which is only forgotten: its
files stay on the team's machine). Deleting an export still being made cancels it: the job, or the agent at its next
report, stops and removes what it wrote; once a deleted export ends, `finish` removes what it wrote.

**Extension points**: a destination is a module of `backend/backend/export_destinations/`, listed in its
`DESTINATIONS`: a subclass of `Destination` with its per-request methods (`of_request`, `refusal`, `describe`, `size`,
`path`, `row_data`, `write`) and its per-row hooks (`what`, `details`, `links`, `email`, `discard`, `delete`,
`measure`, `expire_stale`), and `made_by`: `request` (folders, written in the request), `server` (the `export` job) or
`agent` (rows that wait to be claimed, `export_agents.py`). Nothing outside the package branches on a destination's
name: `/api/v1/exports/<destination>` and its `/preview` (`api/exports.py`), the record (`export_jobs.serialize`), the
email, deletions and retention ask the class. `export_jobs` keeps the record's lifecycle for every destination
(`plan_again`, `finish`, `fail`, `discard`), the agents' endpoints too. `write(export, req, plan, tick)` gets the
plan and calls `tick(nb_done)` often; `export_files.write_with_report` writes the files then the report's files with a
writer of `write_files` (`ArchiveWriter` for zips, `BucketWriter` for the bucket). Exports made later run in the jobs
worker's `exports` lane, `EXPORT_SLOTS` at once. Agents' exports time out in `AgentFolder.expire_stale` (with the
agents' requests, every 20 s, and the hourly housekeeping): queued 15 minutes while their agent can't take them (not
running, or without that folder; a busy agent isn't a reason), or running with the agent silent for 5 minutes (it
reports every 10 s, also during a long download). Adding a destination: its module, its entry in `DESTINATIONS`, and
its entries in the web app's `webapp/src/export/destinations.jsx`: `WHERE` (the dialog's option: label, one-line help,
preview and endpoint, button, what the preview says) and `KINDS` (its records' state tags and "done" callout; a kind
the web app doesn't know shows the record's `destination_label` and `where`).

**Order**: zip download first (it covers most exports: "these 40 images, named to compare"), then the background
archive (big exports, and the email link), then the project's bucket and agents (built), then `qa export`. Arbitrary
bucket URLs typed into the dialog: no; connected once per project, like the runs' buckets.

## 4. Flags: capabilities, not a flag per feature
Rather than a feature flag per button, clients need two facts about the server, sent in `/api/v1/config`:

- **Runs write in a storage the server reads**: `storage.shared_folders`, already a setting. Send it.
- **People can open the server's folders**: what every "Copy path", WebCDE, "A folder I choose", the quota help's
  shell commands and the Inputs tab's "out of reach" filter depend on. On today's on-prem servers it's the same fact;
  derive it from `storage.shared_folders` until a server needs them apart (e.g. runs upload, but people browse a
  mounted copy). Then a setting of its own.

The web app reads them the way it reads `batches` (`batchSituation.js`), and `qa doctor` warns when a project's
qaboard.yaml names a `storage` the server won't read.

**Where people export** is a third capability, derived from the second (§3): `exports.destinations` in
`/api/v1/config`, folders where people open the server's folders, else zips, unless admins list them
(`storage.export_destinations`, the one setting that turns on the bucket and team machines). The web app reads it
with `useExportDestinations()`, `qa agent run --export-to` warns when `agent` isn't in it.

**Path mappings per project: decided not needed** (December 2026). Today's mappings are per site
(`QABOARD_PATH_MAPPINGS`, `QABOARD_PATH_REWRITES`, sent as `path_mappings`). On a cloud server the server's paths mean
nothing whatever the OS, so mappings can't help outputs; the teams' own paths (inputs, the Jenkins Windows runner)
are shown as they are.

## 5. Phases
0. **Before a cloud server opens** [~2-3 days]: the capabilities in `/api/v1/config` (§4); the web app hides path
   copies, WebCDE, "A folder I choose", the legacy export and the quota help's shell commands, and shows inputs out
   of reach; `no_shared_storage` among `qa`'s refusals and checked by `qa doctor`; `Run.series` and `Run.output_dir`
   fixed; the export dialog offers nothing it can't do (until phase 1: no export, with a sentence why).
1. **Exports as archives**: zip download, then the background job with a link (in the app and by email).
2. **Exports by `qa`**: exports run by agents (built), then `qa export` (also for on-prem servers).
3. **On demand**: exports to the project's bucket (built), `log_artifact` on ended runs over HTTP, the tests of a batch from the input
   catalog or from agents, what the server reads from git sent by agents.
