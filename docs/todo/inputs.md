# To do: inputs and collections

What each section means: [README.md](README.md).

- **Inputs and collections** (`backend/inputs/catalog.py`, `qa inputs add`). Design: `docs/design/inputs-and-collections.md`.
- **Inputs in buckets** (`backend/bucket_inputs.py`, `qaboard/bucket_inputs.py`). Design: `docs/design/bucket-inputs.md`.
  Checked end to end on moto (integration tests) and on seven S3 servers, through nginx (`tests/realworld/s3`); never on Amazon S3
  or R2.

## To fix

### Inputs and collections
- Thumbnail decodes: big files are decoded one at a time per process, so several at once on the server (at most
  `QABOARD_THUMBNAIL_DECODES`); warming covers only `POST /inputs`, not inputs that runs record. Decoder errors are no
  longer cached as "no thumbnail" (`DecodeFailed`, 15 minutes), but nobody sees them in one place: a server-side record
  of failures by format and decoder, on an admin page with the unreachable folders, would. Site decoders read the whole
  file before `from_pixels` subsamples it (400 MB for a 200 MP raw): reading a strided view (a memmap) would be much
  cheaper. [M, ops]
- Pages are `OFFSET`s of a list that moves (new runs bring inputs to the top of "Last used"): inputs can show twice or
  be skipped while scrolling. Jumping to the end of 30k inputs loads every page before it (the grid now asks for the
  pages up to the rows in view, one after the other). Keyset cursors, and pages fetched by the rows in view. [M, perf]
- The metadata facets are counted from `input_metadata` (rows kept by triggers, `backend/inputs/metadata_sync.py`) in a store
  per scope and process (`backend/inputs/metadata_store.py`, 36 MB for 2M rows, shared through Redis; `QABOARD_METADATA_STORE=0`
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
- Inputs are never removed: `test_inputs` and `input_projects` rows stay when their runs are deleted, hard deletes
  too. Projects that generate inputs (a new file, a unique name per run) pile up inputs nobody can run again, hidden
  by the live filter (`input_projects.hidden_runs`): every query still reads their rows (500k hidden: ~35 ms more),
  and a full refresh (after runs are restored) looks them all up (~1.5 s). Prune `input_projects` rows whose runs are all gone (not those of
  collections). [M, perf]
- Metadata keys with a few other values (`"n/a"` among numbers) stay values to tick in the facets, without histogram (a
  range in the URL still filters their numbers): a histogram of a mixed key's numbers. [S, behaviour]
- Windows runs that send `a\b.png`, and UNC databases (`//server/share`), aren't normalized like `qa inputs add`
  does: the same file can be two inputs, and its folders are one name. [M, data]
- Missing files (`file_missing_since`, `backend/inputs/files.py`): only the thumbnails of inputs people scroll past and
  "Check files" mark them; nothing checks in the background, so a deleted folder nobody opens stays listed. A
  scheduled job per data folder would. The reachability rule (database and deepest existing folder not empty) can be
  fooled by a mount point that has a stray file, or by a nested mount whose parent has other folders and whose own
  mount point is gone: those files are marked missing, then cleared once found again. `qa batch` on a collection
  still tries the missing members and fails on each, instead of skipping them or refusing up front. The "file
  missing" date is when the server first saw it gone, not when it was deleted. [S, behaviour]

## To decide

### Annotations
- Annotations are shared like the inputs they're on, across projects: someone who can open an input but not a project can learn
  the names of its sets, their authors, and the project's when a run used a set restricted to it (`data.annotations`). Accepted for
  on-premise servers, whose people read the same storage. To clarify for servers where they don't: hide them like `made_from` hides
  runs (`backend/inputs/lineage.py`), or share by namespace like `inputs.shared_by`. [S, behaviour]
- Set names are like paths, but nobody owns a prefix: anyone can make `alice/annotations` before alice does (her first box then goes
  to `alice/annotations-2`). Reserve people's names? [S, behaviour]

### Collections from runs, lineage
- Exported files saved as a collection (`backend/export_collections.py`) live in the export's folder: deleting the
  export (Storage usage → Exports, or by hand) leaves the collection with missing files, found by thumbnails and
  "Check files". Storage usage doesn't say that an export backs a collection, nor refuses to delete it. [S, behaviour]
- Lineage (`input_edges`) is written only by "Save as a collection" in the Export dialog: `qaboard.inputs.add(...,
  derived_from=)` (`docs/data-plan.md`) isn't built, so scripts that make derived data can't record where it came
  from yet. [M, API]

### Inputs and collections
- The roadmap calls inputs and collections experimental, but `user-guide/inputs-and-collections.mdx` and `inputs.mdx`
  have no `:::caution[Experimental]` (STYLE.md). Decide which is right. [S, docs]
- Input metadata is shared by the projects of the input's scope (`test_inputs.data.metadata`; every project of the
  server unless `inputs.shared_by: namespace`, `backend/inputs/scopes.py`): `POST /inputs` (`qa inputs add`,
  `qaboard.inputs.add(metadata=)`) merges what it's sent, so a developer of one project can change the metadata other
  projects see for an input they share, until their next run sends its own (runs replace it, `api/outputs.py`). It is
  audited (`input.add`, `with_metadata`). New servers set up for several organizations save `namespace`
  (first_admin.py `PROFILES`); those of one organization share them by server: `namespace` can't be undone once a
  server has inputs, and makes results need a token even where admins chose `ingest.auth: warn`. Per-project
  metadata, or only adding keys, when metadata becomes filters. [M, behaviour]
- A filter that is a value, not text, compares like Python in batches (`iterators.match`: `hdr: 1` matches `true`, and
  `changed: true` matches `1`), like JSON on the server (it doesn't). Making batches strict would silently empty those
  of projects whose `metadata()` returns 0 and 1: warn first. [S, behaviour]
- Sidecar rules are per site (`QABOARD_INPUT_SIDECARS`), not per project: a project with its own conventions needs
  them in qaboard.yaml, which the server would read from the commit's artifacts. [M, API]
- "Batches that ran it" tells which batches *ran* on an input, not which batch files *list* it: a batch that never ran,
  or shared batch files of another repository, don't show. Saying "used in `qa/batches.yaml`, batch `night`" needs the
  server to read each commit's batch files (it has them for commits with artifacts) and resolve their inputs. [M, feature]
- Inputs whose database is relative (`database: tests/data`, relative to the project's qaboard.yaml folder in the
  repository) have no viewer (the server reads absolute paths only), and as thumbnail the preview their runs sent
  (`backend/inputs/previews.py`); the web app says they're "in the
  repository", and `qa run` warns when the commit doesn't have the input as it is (`git.input_git_state`, the run's
  `data.input_git`, a tag in the viewer's runs). Left: their identity is (database, path) across every project, and
  across commits. Two repositories' `tests/data/a.png` are one input, with one metadata (global); one path is one input
  at every commit, whatever its content then, so runs compared across commits may have run on different files.
  Fix: servers with `inputs.shared_by: namespace` already keep them per repository (`test_inputs.scope`,
  `backend/inputs/scopes.py`); for the others, the job that splits the shared rows by the repositories that ran them
  (`docs/design/input-identity.md`, release 2), then drop the unique constraint on (database, path); and record the input's git blob id with each run (`git ls-files -s`, free) to tell when the
  content changed between two runs compared. `qa` doesn't check LFS files that weren't fetched. [M, behaviour]
- Path mappings (Linux paths to Windows shares, `QABOARD_PATH_MAPPINGS`, sent in `/api/v1/config`) are one list for the
  server. Fine when everyone shares one storage; a server whose namespaces mount different storages needs them per
  namespace or project, set by their admins, with the server's as the default
  (`docs/design/input-identity.md`). [M, behaviour]
- QA-Board expects inputs to exist where runs start, but those in connected buckets ("Inputs in buckets"): it
  doesn't know where a dataset comes from, and fetches nothing else. Teams that download datasets before runs (into the
  checkout, a cache on the runner) script it around `qa`. A product gap more than a bug: decide with `docs/data-plan.md`
  what QA-Board should manage. [L, product]

### Inputs in buckets
- **A bucket name is one storage per server** for inputs: the first scope to connect a name keeps it, which on a
  multi-tenant server lets a tenant squat a name (admins disconnect it). `s3://` only: no `gs://`, `az://`.

## To check

### Annotations and crops
- The facts' facets join every match's facts (an EXISTS per input for the filters, a join for the counts), not measured
  on 100k annotated inputs. They're cached apart from the metadata facets, by the facts' generation, one for the server.
- The editor (`webapp/src/image-viewer/regionEditor.jsx`) was tried in Chromium only: drawing, moving and resizing on a
  touch screen, in Firefox and Safari, and in full screen.

## Waiting

### Inputs and collections
- `?database=` still filters (older links), but the web app no longer offers it, nor shows databases: only full
  paths and their folders. Remove the parameter and the `databases` facet once no link uses them. [S, API]

## Known limits

### Annotations and crops (`backend/api/input_facts.py`, design: `docs/design/annotations.md`)
- Every thumbnail is decoded again once after the upgrade: thumbnails now apply the EXIF orientation, and the disk
  cache's keys and the ETags carry `thumbnails.THUMBNAILS_VERSION` so that unrotated ones don't mix with rotated ones.
- Inputs only a site decoder reads, without `image.info['qaboard_size']`: their size stays unknown, and nobody draws on
  their preview. The viewer's preview is decoded once more per process to learn it (`sizes_unknown`); header reads that
  said nothing aren't tried again for the same file version (`probes_failed`, per process).
- Nobody draws on a folder input's pictures (which file would a box be on?), nor on the preview of an input in a bucket
  when browsers can't decode its format (the server doesn't record those files' sizes).
- Names are unique among the sets the same people see: from a project, one restricted to it and one seen from everywhere can have
  the same name. `view.images.annotations` then shows both.
- `GET /fact-sets` lists the sets that everyone sees only once they have a box on one of the project's inputs. To draw in someone else's before,
  type its name in **New set…**: the answer offers it.
- A crop's run is a parameter (`input_region` in `extra_parameters`), for its folder and its identity: the filter box searches it, not the
  annotation's labels, and Trends draw one line per input and configurations, whichever its crop.
- Facts of an input deleted (`test_inputs` row removed) go with it (ON DELETE CASCADE); crops of a collection keep the
  input, and the public id of the box they came from, which may be gone.

### Inputs and collections
- Inputs' metadata has two filter forms, both SQL in one query (`input_catalog.InputFilters`): `only`/`exclude`,
  batch files' filters (`input_collections.match_sql`, checked against `iterators.match` by
  `backend/integration_tests/test_input_filters.py`), that scripts send; and the web app's `meta` (exact values to
  tick, ranges), tied to the facets' counts. The web app could send `only` once facets count like it matches (any
  case, wildcards). Values that are lists or mappings match patterns by their JSON text, written differently by
  Python and PostgreSQL. [S, API]
- Batches filter on what the entrypoint's `metadata()` returns now, `qaboard.inputs.find()` on what the server
  stored from earlier runs and registrations: they differ until runs send the new metadata. [S, behaviour]
- Inputs' dates (`backend/inputs/dates.py`): raw formats' headers, videos' creation time and the EXIF of objects in
  buckets aren't read (Recorded is then the file's date, unless the metadata has one); site decoders could give a date with the thumbnail. PNGs whose
  EXIF is after the pixels are skipped: Pillow decodes them to read it. `qaboard.inputs.find()` can't filter by date. [S, behaviour]
- Folders of the "not on the server" filter are checked in the background, at most once a minute for the server
  (`input_files.unreachable_folders`): a folder mounted again shows its inputs a request or two late. A share that never
  answers holds that check in its process (not the page), so the folders it was checking stay hidden until one of their
  files is found. [S, behaviour]
- "Not on the server" is learned as thumbnails and "Check files" find unmounted folders: until then, a new
  unmounted home lists its inputs (placeholders say why). A folder deleted right under a storage root counts as
  unmounted, not as deleted files: hidden either way. [S, behaviour]
- `input_runs` and `input_batches` (the viewer's "Recent runs" and "Batches that ran it") each read every run of the
  project on the input: ~0.4 and ~0.6 s for 600k runs. Runs in other projects cost little (measured with 1M):
  PostgreSQL starts from the project's batches; hashing them like `HIDDEN_SQL` was slower. [S, perf]
- The Inputs page's tree asks for a folder's subfolders when it's opened (`facets=folders`, one query per open folder,
  again when a filter changes): fine for a few open folders, slow with dozens on 100k inputs. [S, perf]
- The triggers make inserting inputs with metadata ~5 times slower (10k inputs, `POST /inputs`' maximum: ~1-1.6 s);
  new keys and values are inserted in order, but two bulk inserts of the same new values still wait for each other.
  [S, perf]
- Cached facets don't see what SQL run by hand changes (metadata, missing files) for a day (`FACETS_TTL`), nor, without
  Redis, what other processes change for 5 minutes. The live filter (`input_projects.hidden_runs`) is refreshed when runs
  are deleted, restored or removed through the ORM (`watch_live_runs`); SQL that sets `outputs.deleted` or deletes
  outputs without the ORM is seen within a minute (restores within an hour), and so are deletes in a process that
  doesn't reach Redis. Each process refreshes a project once per change: N processes, N refreshes. [S, behaviour]
- Previews that runs send of inputs the server doesn't read (`backend/inputs/previews.py`, `qaboard/input_previews.py`):
  only for files that Pillow or the site's thumbnail decoders read where the run is (the site package must be
  installed there; no hook for one project's own formats); a folder input's is one image, without the frames its tile goes through elsewhere; audio, text and
  other files in a repository have nothing to open (the server never reads them; runs could upload small ones);
  kept in the thumbnails' cache, so the least recently shown are lost until their input runs again; never replaced
  when the file's content changes (one per project and input, until pruned); inputs added with `qa inputs add`
  have none before their first run. [M, behaviour]

- Folder inputs (`qaboard/input_folders.py`): what they are is guessed from names, then a look at two pictures. Cameras in
  folders nobody names so (`a/`, `b/`) are "views" or folders; two unrelated sets of numbered photos that look alike pass
  for a sequence. At most 20,000 names are read per folder, in the order of the file system: past that, the "middle"
  is that of the names read. A file replaced in place in a subfolder isn't seen before its folder changes. In
  buckets, 5,000 names, listed again after an hour. Existing embeddings of folders stay those of their first image
  until the model changes. [M, behaviour]

### Inputs in buckets
- **The cache trusts sizes and modification times** (not ETags: multipart ETags aren't hashes); with servers that
  don't send `modified`, sizes only. Files removed from a folder input stay in the cache. Nothing evicts the cache.
  Downloads are locked per file with `flock` (`.locks/` in the cache): none on Windows, and none on shared disks
  whose file system ignores locks (some NFSv3 setups): runs then each download, and the atomic rename keeps it safe.
- **`qa run` asks the server each time**, also for a cached input: no offline runs without a mount. Signed URLs
  live an hour: a folder input whose downloads queue longer than that fails (5,000 files at most anyway).
- **Filters that read files at batch time**: a custom `metadata()` used by `only`/`exclude` downloads every input
  the batch lists first (`iterators.filter_metadata`), where `qa batch` runs: a few at a time for a glob or a
  collection, one after the other for inputs that the batch names one by one. Entrypoints' own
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
