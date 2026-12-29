# Inputs and collections (rollout 1 of 5)

The full design, with the later rollouts (annotations, training caches, kept outputs, imports), is in the
"Input catalog and collections" design doc. This page is the contract for rollout 1: what ships, the data model,
the API, and what's left for later. Backend, CLI and web app are built against it.

## What ships

- **An Inputs tab per project**: every input that runs of the project (and of its subprojects) used, or that was
  added before any run (`qa inputs add`, `qaboard.inputs.add()`, `POST /inputs`), with a thumbnail,
  searchable by full path, filtered by folder (a prefix of the full path) and by metadata, by default only inputs that still have runs
  that weren't deleted. Clicking an input opens it full screen in the image viewer, with the runs that used it.
- **Collections**: select inputs, save them as a named collection of the project (`night/hard-cases`). Collections are
  versioned: saving changes makes a new version, older versions never change (`night/hard-cases@2`). They belong to
  a project, subprojects see them too. They are archived, never deleted. Who created each version is recorded.
- **A Collections page**, next to Inputs under the sidebar's **Data** entry (two pages of one area, `docs/data-plan.md`): the project's collections
  and its ancestors', searchable, grouped by name prefix, pinned and favorites first.
- **A page per collection**: its inputs (same grid as the Inputs tab), its versions, how to use it from Python and
  from qaboard.yaml.
- **Favorites and team pins**: users star collections; developers pin a collection for one of their groups,
  owners for everyone on the project. The sidebar lists pinned and favorite collections, like milestones.
- **`collections:` in batches** (next to `inputs`) and `qaboard.collections.get()` in Python, resolved by the server.

Not in rollout 1: annotations and crops (rollouts 2-3), training caches `inputs.load()` (3), kept outputs, labels,
drafts (4), imports, derivatives, "Used in runs" filters by origin/team, retiring (5).

## Data model

Inputs stay global (`test_inputs`: `database` + `path`, an integer `id`). We expose that id: collections reference
inputs by id, never by path, so namespaces can be added later.

```
input_projects            which projects used which input: the Inputs tab reads only this table
  test_input_id  int  FK test_inputs.id ON DELETE CASCADE   ┐ primary key
  project_id     str  FK projects.id    ON DELETE CASCADE   ┘
  first_run_at   timestamp
  last_run_at    timestamp      index (project_id, last_run_at desc)
  runs           int            how many outputs were created (not decremented on delete)

collections
  id            serial
  project_id    str FK projects.id ON DELETE CASCADE
  name          str             "night/hard-cases": "/" nests groups, normalized like milestone groups
  description   text
  created_by    int FK users.id ON DELETE SET NULL
  created_at, updated_at
  archived_at   timestamp null  archived: hidden by default, still resolvable
  latest_version int
  shared        bool            default true; false: personal, only created_by sees it
  unique (project_id, name)

collection_versions       immutable once written
  id, collection_id FK ON DELETE CASCADE, version int, unique (collection_id, version)
  created_by, created_at, notes text, size int

collection_members
  version_id FK collection_versions.id ON DELETE CASCADE, position int   primary key (version_id, position)
  test_input_id FK test_inputs.id  (ON DELETE RESTRICT: inputs of collections are never removed)
  region jsonb null               reserved for annotations (rollout 2), always null now

collection_favorites      (user_id, collection_id) primary key, created_at
collection_pins           (collection_id, group_id) unique, group_id null = everyone; pinned_by, created_at
```

Inputs can be added before any run (`input_catalog.add_inputs`): rows with `runs = 0`, whose `first_run_at` and
`last_run_at` are when they were added, until their first run sets both. They pass the "has live runs" filter (it
hides inputs whose runs were all deleted, not inputs waiting for their first run), and collections can have them.

`input_projects` is upserted when an output is created (`api/outputs.py`, where `TestInput.get_or_create` runs, and
runs imported from storage scans, `jobs/storage_actions.py`), for the batch's project: in a savepoint of the run's
transaction, only for new outputs (a run's status updates don't touch it). The migration backfills it from outputs →
batches → ci_commits (one `INSERT ... SELECT ... GROUP BY`, `ON CONFLICT DO UPDATE` with the earliest first run, the
latest last run and the most runs: the app may have recorded runs before the migration). A project's inputs are those
of `input_projects` rows for the project or its subprojects (`project_id = P or project_id LIKE 'P/%'`, escaped).

"Has live runs" (the default filter) hides the scope's inputs whose runs in scope were all deleted. Which ones is
computed once (`input_catalog.HIDDEN_SQL`: per input of the scope, a lookup in the partial index
`ix_outputs_live_test_input_id_batch_id` (`outputs (test_input_id, batch_id) WHERE deleted IS NOT TRUE`, built
CONCURRENTLY by the migration) until one of its runs is in the scope's batches, hashed once), and kept in the
database: `input_projects.hidden_runs` (migration b9d1f3a5c7e2), the number of runs the input had in the project when
all were found deleted. Queries read a column of the scope's rows (`hidden_runs = runs`, hidden in every project of the
scope): nothing sent with them, nothing that grows with how many are hidden. A new run shows its input at once (one more
run). `ensure_hidden` refreshes a project before its queries, writing only the rows that change:
- runs deleted or removed through the ORM (`watch_live_runs`, counters in Redis), or every minute: only the rows not
  hidden (deletes can only hide inputs), ~0.1 s for 20k inputs whatever is hidden;
- runs restored (or a bulk UPDATE of outputs), or every hour: every row, ~1.5 s with 500k hidden inputs.
SQL that bypasses the ORM is seen within the minute (restores: the hour). Before, the list was cached in Redis and sent
as two arrays with each query: ~1.3 MB of SQL per 100k hidden inputs, and past what fits in `work_mem` (500k on
PostgreSQL 16, fewer on 12) PostgreSQL stopped hashing it and compared every row with the list: minutes. See "Cost".

## Names, versions, inheritance

- Names: 1-200 characters, `[A-Za-z0-9._ -]` segments joined by `/`, normalized (`" night / hard "` → `night/hard`).
- A reference is `name`, `name@3` or `name@latest`. From project P it resolves to P's collection, else to the nearest
  ancestor project's (`a/b/c` looks in `a/b/c`, `a/b`, `a`). A reference can also name the owner explicitly:
  `a/b:night/hard@2` (project, colon, name).
- Saving changes to a collection creates version N+1 with the full list of inputs (no diffs), and fails with 409 if the
  client's `base_version` isn't the latest (someone saved meanwhile): the web app then asks to reload or save anyway.
- Archived collections are hidden from lists unless asked, keep resolving, and can be unarchived.

## Permissions

New permission `collections.write`: (`developer`, `act`), like `milestones.write`.

- Read inputs, collections, versions: `project.read` on the project asked about. A collection of an ancestor project
  is readable from a subproject the user can read.
- An input is **visible from a project** when runs of the project, or of its subprojects the user reads, used it
  (`input_in_scope`), or a collection the project sees has it in a version (`in_collections_of`: its own or an
  ancestor's, shared or the user's personal ones). `GET /inputs/<id>`, its thumbnail and its file need `?project=`
  (400 without, `invalid_project`) and answer 404 (`input_not_found`) for inputs not visible from it, whether they
  exist or not: ids are sequential, and the file rules alone would show any project's inputs to whoever reads the
  storage. The thumbnail and the file also follow the file rules (`readable_file`). The web app sends the project it
  shows (`thumbnail_url(project, input)`, `input_file_url(project, input)` in `webapp/src/inputs/api.js`).
- Create, save a version, rename, describe, archive: `collections.write` on the collection's project.
- **Personal collections** (`collections.shared` false, like personal milestones): anyone signed in who reads the
  project makes them, and only their creator (`created_by`) sees them: in lists, pages, `/collections/resolve` (their
  own `qa batch` and scripts), and as a way to see an input. Their creator edits them without `collections.write`.
  They share one with the project (`PATCH {shared: true}`), which needs `collections.write`, or make it personal
  again; nobody else can. Names stay unique per project, personal ones included: a name someone else's personal collection has answers 409 without its id. Making one personal removes its pins. The web app saves personal ones by
  default ("Who sees it": Only me / Everyone on the project). Pins are for shared collections only.
- Favorite: anyone who can read it.
- Pin for a group: `collections.write` and membership of the group; pin for everyone: `project.access` (owner).

## API (all under `/api/v1`, JSON, documented in `backend/backend/openapi.yaml`)

Project ids contain slashes, so they're passed as `?project=`.

| Method | Path | What |
|---|---|---|
| GET | `/inputs?project=&q=&folder=&meta=&only=&exclude=&database=&recorded=&modified=&tz=&live=1&missing=hide\|show\|only&sort=last_run\|first_run\|recorded\|modified\|owner\|runs\|path\|path_desc\|name\|meta:<key>\|meta_desc:<key>&limit=100&offset=0&facets=` (`facets=folders`: the count and folders only; `facets=metadata`: without the folders. The web app asks for pages with `facets=0`, shown at once, and for these two apart) | `{inputs: [Input], total, root, location, here, folders: [{folder, name, count}], databases: [{database, count}], metadata: [{key, count, distinct, values}], missing}`, see "Full paths" below; `missing`: how many match but for their missing file (see "Missing files"). The facets are counted on the first page only (null after, unless `facets=1`) |
| GET | `/inputs?...&fields=id` | the same filters, `{ids, total, too_many, max}`: the ids of every match in the list's order, for "Select all matching" (no page, no facets). At most 50,000 (`max`, a version's limit): more, and `ids` is empty, `total` null, `too_many` true |
| POST | `/inputs` `{project, inputs: [{database, path, metadata?}]}` | adds inputs before any run: `{inputs: [{id, database, path, new}], added, known}`. `path` relative to `database` like runs send them, `metadata` merged into `data.metadata` (where runs write theirs; inputs are shared by projects, see docs/todo/inputs.md). `database` normalized like runs send it (`/mnt//data/` is `/mnt/data`). 10,000 per request, `collections.write` |
| POST | `/inputs/check-files?<GET /inputs' filters>` `{after}` | checks the files of the inputs that match (`missing` ignored), a chunk of 500 by id per request (at most 10 s): `{checked, found, missing, unknown, marked, cleared, after, done, unreachable: [{folder, count}]}`. Signed in, `project.read`; audited (`input.check_files`) when it marks or clears. See "Missing files" |
| GET | `/inputs/<id>?project=` | `Input` + `runs`: the 50 latest outputs of the project using it (`id, batch, commit, branch, user, origin, created_date, deleted, is_failed, output_dir_url`), `runs_count`, `batches` (those that ran on it: `batch, project, runs, last_run_at, commit, branch`) and `collections` (those that have it: `id, name, project, latest_version, versions, in_latest`) |
| GET | `/inputs/<id>/thumbnail?project=&size=256` | a JPEG, cached; 404 when no decoder reads the input (the web app shows a placeholder). Visible inputs only, see below |
| GET | `/inputs/<id>/file?project=` | redirect/serve the input's file for the image viewer, when it is an image format the viewer reads. Visible inputs only |
| GET | `/collections?project=&archived=0` | `{collections: [Collection]}`: the project's and its ancestors', with `favorite`, `pinned_for: [group]` |
| POST | `/collections` `{project, name, description?, inputs: [id], notes?}` | creates it with version 1 → `Collection` (201), 409 if the name exists |
| GET | `/collections/<id>?version=` | `Collection` + `version: {version, created_by, created_at, notes, size}` + `versions: [...]` |
| GET | `/collections/<id>/inputs?version=&q=&limit=&offset=` | members as `Input`s, in their order |
| POST | `/collections/<id>/versions` `{inputs: [id], base_version, notes?}` | new version → 201, 409 if `base_version` is stale |
| PATCH | `/collections/<id>` `{name?, description?, archived?}` | |
| PUT/DELETE | `/collections/<id>/favorite` | |
| PUT/DELETE | `/collections/<id>/pins` `{group: id \| null}` | |
| GET | `/collections/resolve?project=&ref=night/hard@2&metadata=` | for the CLI: `{collection, version, project, inputs: [{id, database, path}]}`; `metadata=1` (scripts, not `qa batch`): each input with its `metadata` |
| GET | `/collections/<id>/export.yaml?version=` | the YAML shown in the web app |

`Input`: `{id, database, path, name, folder, full_path, data, runs, first_run_at, last_run_at, thumbnail_url}`; GET
/inputs/<id> adds where the viewers read it when the server does (`file_url`, `size`; a folder's `is_folder`, `files`)
(`thumbnail_url`: `/inputs/<id>/thumbnail?project=`, the project the request was about).
`GET /collections` also answers `archived_count`: the web app offers to show archived collections only when there are some.

### Full paths, folders and metadata

Inputs are stored as `database` + `path` (runs and batch files name them so), but users see one **full path**, the two
joined (`input_collections.full_path`, `input_catalog.full_path_sql`): the database is only the first folders of it.
Folders were relative to each database before: `night` in two databases was one folder, and paths were copied
without their database.
- `folder` is a prefix of the full path (`/data/x/night`). A relative one (links from before) matches the full path of
  relative databases, or the path in any database.
- `root`: the deepest folder every match is in, whatever `folder` (where the breadcrumb starts); `location`: the
  deepest folder of the matches in `folder`, at least `folder` (chains of single folders are skipped); `folders`: the
  next level under `location`; `here`: the matches right in it. Common prefixes come from the bytewise smallest and
  largest full paths (`COLLATE "C"`).
- The search matches the full path.
- `meta` is JSON, for every key `[values]`: inputs whose `data.metadata[key]` (compared as text, `->>`) is one of
  the values, or `{min, max}` (a bound null or left out: none): inputs whose `data.metadata[key]` is a JSON number in
  the range, inclusive. Only `jsonb_typeof = 'number'` values are cast, behind a `CASE` (an `AND` doesn't fix the
  order): `"n/a"`, `"800"` (a string) or `true` never match a range and never fail the query. Ranges compare numbers,
  so `"800"` stored as text is a value to tick: projects that want ranges write numbers.
  Or `{text: words}` (`text_terms`, `text_sql` in `inputs/collections.py`): the value contains all the words, in any case
  and order, `-word` and `"two words"` like the other searches, `*` for any text. Only words left out: the inputs
  without the key stay, like `{not: [values]}`. No regular expressions: people type names, and a typo must not be an error.
- `metadata` lists the 50 most common keys: `type` (`number`, `string`, `boolean` when all their values have that
  JSON type, else `mixed`), their 20 most common values, and for numbers `min`, `max`, `integers` and a `histogram` of
  20 bins `[start, end)` (the last one holds the max; integers spanning fewer than 20: a bin per integer). Everything
  comes from one query over the distinct (key, text, type) triples: the histograms bin the distinct values weighted by
  their counts, no query per key. A key with a filter is counted without its own filter (one more query per filtered
  key), so users add values or move the range on the same extent.
- `GET /inputs/metadata-values?key=&search=` and the same filters: the key's values that have the search's words, the
  20 most common (the facet lists 20, users search the others): exactly the values that `{text: search}` keeps, by the same
  `text_sql`. Same SQL (`key_facet`), with an `ILIKE` per word on the distinct values. A separate endpoint, not a parameter of `GET /inputs`: it would count a page and every facet for nothing.
- The web app shows numbers with more than 3 values as a histogram over a range slider, with min/max inputs (a bar
  sets the range to its bin); numbers with 3 values or fewer, text and true/false as values to tick (0/1 flags or two
  exposures are faster ticked than dragged); a filter in the URL decides (a link may tick numbers). The whole extent
  is no filter. Keys with more than 5 values have a text box: typing sets `{text}` (300 ms after the last key) and lists the
  values it keeps; ticking one replaces it, and the box then only finds values to tick. Only the box when each input has its own value
  (capture ids: `distinct` = `count`).
- Cost, measured on 20k inputs with 15 metadata keys in a project, 200k inputs and 2.3M runs in others (PostgreSQL 16):
  - `test_inputs` stores `meta` (data.metadata as jsonb) and `full_path`, generated columns: `data` is `json`, and
    `data::jsonb` parsed every input again in every pass (~300 ms per pass), the full path rebuilt per row ~150 ms.
  - The scope drives the lookups (`SCOPE_INPUTS`, one by id per input of the scope): joined, PostgreSQL read every
    input of every project, so the cost grew with the server, not the project.
  - One query per facets request (the folders' location is computed in SQL, each filtered key's facet is a column),
    without JIT (`no_jit`: these queries are estimated above `jit_above_cost`, compiling cost ~60-90 ms each time).
    `facets=folders|metadata` answer no page.
  - Then: a page 0.06-0.15 s, the count and folders 0.12-0.3 s, the metadata 0.2-0.6 s (1.2 s unfiltered with a
    subproject: expanding and grouping 300k keys and values is ~0.5 s of it). Before: 1-1.6 s each.
  - The facets are cached (`cached_facets`) while `facets_version` is the same, a day at most: how many inputs the
    scope has, its latest input id, one counter for the server bumped when metadata changes (`POST /inputs`, runs
    that send other metadata, files found missing: projects share inputs), and the count and ids of the inputs the
    live filter hides (read after it's refreshed: runs deleted or restored, a new run that shows an input). Cached:
    ~20 ms. A new filter is always a miss: the cache helps going back. Until December 2026 they expired after 5
    minutes, and the version had a counter of the server's run deletions instead of the hidden inputs: the first
    visit after 5 quiet minutes, or after any deletion anywhere, counted again (a store rebuilt: ~2 s for 2M rows).
  - Requests never wait for what can be ready for the next one (`backend/background.py`: one thread per process,
    only when a request asks; December 2026). A page people open once a day always found its inputs changed, and its
    first visitor waited for both:
    - The metadata store: when the scope's version changed, `served_facets` counts with the scope's last store (kept
      a week in Redis), answers `stale: true`, and the next store is built in the background. The web app asks again
      every 2 s until the answer isn't stale. The matches, the total and the folders are always current. 2M rows,
      after a new input: 0.3 s instead of 2.6 s, exact ~6 s later. The first time ever, the request builds it.
    - The live filter: `ensure_hidden` asks for the refresh and the queries read what the last one wrote, so an
      input whose runs were all deleted is hidden a request late (a new run still shows its input at once). One
      process refreshes per generation (`claim_refresh`, in Redis), not each of them.
    Each `/api/v1/inputs` answer says where its time went in `Server-Timing` (`backend/server_timing.py`: `version`,
    `folders`, `page`, `matches`, `store`, `count`, and `facets` with cached, computed or stale), like every answer its `total`.
    What's left for an unfiltered first load after a change is `matches` (~0.25 s for 67k inputs): reading the scope.
  - The live filter, measured again with a year of CI: 20k inputs, 6,000 batches and 2.6M runs in the project (70%
    deleted), 4.8M runs in all, on PostgreSQL 12 and 16 (the alpine images, `services/db/qaboard.conf`'s settings).
    It was an `EXISTS` in every query, so in each of the 3-4 requests a filter change sends (a page, the count and
    folders, twice with a folder, the metadata): ~0.1 s on PostgreSQL 12 (a lookup per input, by
    `outputs.test_input_id` then its batch and commit), ~0.3 s on 16, which hashed every run of the server not deleted
    (1.5M rows: its cost grew with the whole server's runs; PostgreSQL 14+ chooses between the two plans when planning).
    On 16 a page took 0.35 s, 5 times longer than on 12. Computed once and cached (`HIDDEN_SQL`, ~0.06-0.1 s on both,
    as a scalar subquery so no version hashes the server's runs, an input with 1M runs elsewhere included), then:
    | median, ms (PG 12 → 16)  | before: page | count+folders | metadata | after: page | count+folders | metadata |
    |--------------------------|-------------:|--------------:|---------:|------------:|--------------:|---------:|
    | no filter                | 83 / 326     | 211 / 386     | 998 / 876 (cached) | 70 / 51 | 142 / 120 | 1015 / 792 (cached) |
    | a folder (+ the tree's root) | 73 / 348 | 167+206 / 387+401 | 348 / 499 | 61 / 46 | 83+118 / 80+99 | 277 / 245 |
    | a search token           | 73 / 401     | 180 / 383     | 385 / 523 | 75 / 58    | 80 / 113      | 323 / 305 |
    | a value ticked           | 65 / 328     | 193 / 370     | 433 / 547 | 73 / 52    | 117 / 94      | 390 / 265 |
    | a value and a range      | 70 / 342     | 208 / 400     | 380 / 530 | 71 / 76    | 125 / 130     | 377 / 255 |
    The first request after the list expires or changes pays ~0.05 s more. What was left was the metadata: expanding
    and grouping every key and value of the matches (~50 µs per input with 14 keys on PostgreSQL 12, ~25 µs on 16).
    Tried, no gain: `work_mem` (the sorts fit), `enable_sort = off`, grouping with `COLLATE "C"` (-8% on 12), the keys
    first then a lookup per key (+30%), and a live set from the scope's batches (a new index `outputs (batch_id,
    test_input_id)`: 0.1-0.17 s, no faster than the lookups). Grouped by `jsonb_each`'s text and type; grouping by
    the jsonb values cost +50%, by their JSON text (`::text`) +130%.
  - The metadata facets, then (`backend/benchmarks/inputs/`, same data, median of 9, PostgreSQL 12 / 16):
    1. The metadata as rows, kept by triggers on `test_inputs` (`backend/inputs/metadata_sync.py`): `input_metadata` (an
       input, a key's id, its value's id, its JSON type), dictionaries of keys and of values (text, and number when it
       reads as one). Grouped by integer ids, with the keys' ids until the last SELECT, the top 20 values by a bounded
       sort per key, bins with `div()`: no JSON read, no text grouped. Alone: unfiltered 1.18 s → 0.47 s on 12, a
       filter 0.30-0.38 s → 0.14-0.24 s; 16 alike. The floor is a lookup per input (~2 µs on 12) in `test_inputs` for
       the matches, again in `input_metadata` for the facets, and again for each filtered key's facet.
    2. Counted in memory (`backend/inputs/metadata_store.py`): per scope, `input_metadata`'s rows as numpy arrays and what
       the facets need of each value (its key, text, number as a float and exactly, its rank in the database's
       collation for ties), built from SQL on a miss, kept while `facets_version` (without the live filter) is the same,
       at most `FACETS_TTL`, shared by processes through Redis (the latest per scope; one process builds it, a lock in
       Redis, the others wait for its copy). SQL still says which inputs match, and which metadata
       filters each passes, in the query that counts the folders; the metadata filters are evaluated once per input in
       `m` (`m.passes`) instead of in every count. Counting: 8-20 ms. A store: ~6 MB for 20k inputs with 15 keys (~40k
       distinct values), built in ~0.45 s (12) on a miss; scopes above `MAX_ROWS` (`QABOARD_METADATA_STORE_MAX_ROWS`, 5M rows; 1M until December 2026) are counted in SQL
       (1.), and so is everything when building or counting fails (in a savepoint), or with `QABOARD_METADATA_STORE=0`.
       A process keeps 2 × `MAX_ROWS` at most, the oldest go first. 2M rows (67k inputs with 30 keys, 214k distinct
       values): built in 1.8-4 s (~350 MB at its peak), 36 MB kept, 26 MB in Redis; counting 0.2 s, against 1.35 s in SQL.
    3. (precomputed unfiltered counts) not needed.

    | metadata, median ms (PG 12 / 16) | before | after (1. + 2.) | its count+folders, after |
    |----------------------------------|-------:|----------------:|-------------------------:|
    | no filter (uncached)             | 1182 / 711 | 102 / 100 | 98 / 82 |
    | no filter, with a subproject     | 973 / 618  | 107 / 87  |         |
    | a folder                         | 301 / 178  | 80 / 96   | 72 / 61 |
    | a search token                   | 313 / 265  | 75 / 76   | 71 / 64 |
    | a value ticked                   | 379 / 269  | 92 / 85   | 77 / 92 |
    | a value ticked, with a subproject | 358 / 249 | 125 / 96  |         |
    | a value and a range              | 313 / 253  | 118 / 89  | 109 / 88 |

    The metadata now costs about what the count and folders cost: what's left is shared, the matches (`m`, ~50 ms of
    lookups on 12). The tests compare both ways of counting (`test_metadata_facets_in_memory_are_those_of_sql`, every
    test of `test_input_catalog.py` runs with each), and the benchmark's answers were the same before and after for 48
    filters and scopes. Writes: inserting 10k inputs with metadata (`POST /inputs`' maximum) 0.2 → 0.9 s on 12 (1.6 s
    on 16), a run's metadata +2-5 ms; updates that don't change it (files marked missing) cost the same. The
    migration fills the rows: ~15-30 s per 200k inputs.
`Collection`: `{id, project, name, description, created_by: {id, user_name, full_name}, updated_by (who saved the latest version), created_at, updated_at,
archived, latest_version, size, favorite, pinned_for, ref}` (`ref`: `name` or `project:name` when inherited).

Limits: 50,000 inputs per version (413 above), names 200 characters, descriptions and notes 20,000.

### Thumbnails
**Folder inputs**: `qaboard/input_folders.py` says what a folder is (sequence, cameras, views, folders, images, videos, files) and
which picture shows it, for the server's disks, buckets (`backend/backend/inputs/folders.py`: `Disk`, `Bucket`) and the previews
runs send. `describe()` reads names only, bounded (20,000 per folder, 40 folders, no stat for known extensions);
`choose()` looks at a few small pictures: is the middle frame blank, do two neighbours look alike (else they are photos,
not frames). Cost of a tile, folders of 10 / 1,000 / 100,000 files: 23 / 24 / 46 file system calls the first time, 5
afterwards (what was found is kept with the thumbnails, until the folder's or a listed subfolder's modification time changes).
- `GET /inputs/<id>/thumbnail` of a folder: one picture, or several side by side (cameras, unrelated images), with what
  the folder is in the `X-QABoard-Folder` header: the web app reads it from the browser's cache once the image loaded, no
  request more per tile. `&frame=<n>` is the place of a picture in the folder's `frames` (9 at most), never a path;
  each file is checked where it is served, links resolved.
- Dates use the first picture by name (when the recording starts), smart search the one picture that shows the folder.
- Upgrades: thumbnails are made as people see the tiles, nothing is decoded in bulk. Embeddings and previews already
  there are kept.

Files the server doesn't read (a relative database, a storage it doesn't mount) get the preview their runs sent:
`backend/backend/inputs/previews.py`, `qaboard/input_previews.py`. The answer to a run's start asks for it
(`input_preview: {input_id}`), `qa` and the SDK PUT a small image to `/inputs/<id>/preview?project=` from a thread,
the server encodes it again and keeps it per (project, input) in the thumbnails' folder. Per project: inputs can be
shared by projects whose people don't read the same files. Limits: `docs/todo/inputs.md`.


The site's image formats have one hook, `qaboard.images` (`qaboard/images.py`): a module with `EXTENSIONS` and
`read_image(path) -> (values, metadata)`. Everything that needs pixels goes through it: pixel values, diffs and value
tiles (`backend/backend/images.py`), thumbnails and runs' previews (`from_pixels()` makes the image from the values),
and folder inputs, which know these extensions, and those of `QABOARD_IMAGE_SERVERS`, as images. QA-Board itself
imports no site's reader. (It used to import SIRC's `cde` in `images.py`, thumbnails had their own hook that read the same files
again, and folder inputs had a fixed list of raw formats: a folder of `.hex` had no picture.)

`backend/backend/thumbnails.py`: decoders are tried in order: site decoders from the entry point group
`qaboard.thumbnails` (a callable `(abs_path: str, size: int) -> PIL.Image | None`), for files that aren't images
(point clouds, meshes...), then the site's image readers, then Pillow for the formats it opens, then the first frame of videos with `av`. Thumbnails up to 256 px (the grid's)
are cached for a day in the hybrid cache keyed by (path, mtime, size); bigger ones (the viewer's) aren't, browsers keep
them (ETag, a week). Unreadable or missing inputs answer 404 quickly (negative cache). At most 4 decodes at a time for
all the server's processes (`QABOARD_THUMBNAIL_DECODES`, `decode_slots.py`): others wait 5 s, then get 503 with
Retry-After (the grid and the viewer try again).
The input must be visible from the project asked about (Permissions), and its file in a folder the server reads
(same check as the file endpoints: `files.is_readable`, the storage and the data folders admins add,
`backend/data_folders.py`). These checks run before the ETag's: a few queries per thumbnail, 304s included. Warming
(`warm_thumbnails`, after `POST /inputs`) decodes in the server's process, with no user and no request.
- **"No decoder reads it" vs "a decoder failed"**: every decoder returning None (or Pillow's
  `UnidentifiedImageError`) is the first, cached a day, `404 no_thumbnail` ("No preview for .raw"). A decoder raising
  (out of memory, a corrupt file, a site decoder's bug) is `DecodeFailed`: tried again once alone, then remembered 15
  minutes on disk and answered `422 thumbnail_failed` with the error. Before, both were None and cached a day: a
  200 MP raw that ran out of memory among 4 concurrent decodes said "No preview for .raw" in the grid for a day, while
  the viewer's 1024 px size (another cache key, decoded alone) worked.
- Files of `QABOARD_THUMBNAIL_BIG_FILE_MB` (64) or more are decoded one at a time per process (`thumbnails.alone`,
  taken before a slot). Per process only: several uWSGI processes still decode as many big files at once, up to
  `QABOARD_THUMBNAIL_DECODES`.

### Missing files

`test_inputs.file_missing_since` (migration e3a5c7e9f1b2: a nullable column, no rewrite) says when the server found
an input's file missing; the Inputs page hides those (`missing=hide`, the default of `GET /inputs`, of the `fields=id`
selection and of `qaboard.inputs.find()`), counts them (`missing` in the facets) and shows them on demand.
`backend/backend/inputs/files.py` decides, with one rule for every caller: **missing** only when the file isn't there
(ENOENT, or a parent is a file) and its folder is reachable: the input's database exists and isn't empty, and the
deepest folder that still exists between the file and its database isn't empty. Otherwise **unknown**, never marked:
an unmounted volume is usually an empty mount point (or no folder at all), and marking it would hide a whole folder of
inputs. Other errors (permissions, stale NFS handles) are unknown too, as are files the user can't read (the file
rules): we don't tell whether those exist.
- Who marks: the thumbnail endpoint (the inputs people scroll past; not audited: it records the disk's state, changes
  no user data) and `POST /inputs/check-files`. They clear the mark when they find the file.
- Who revives: a run on the input (`api/outputs.py`, a write only when it was marked), `POST /inputs` (`qa inputs add`),
  the thumbnail or a check finding the file. Nothing is deleted: runs and collection members keep their rows.
- The checks' file rules run in the request's thread (they read the user and the database); only the `stat`s run in 16
  threads (network shares: 1-10 ms each).
- Cached facets: a change bumps the project's generation (`input_catalog.metadata_changed`, in Redis and in the
  process). Other projects that have the input see it within `FACETS_TTL`.
- Collections: `GET /collections/<id>/inputs` says how many of a version's inputs are missing (`missing`, first page):
  the page warns that batches on it would fail on them.

### Dates

"What did we record last week", "the images from about a year ago": `backend/backend/inputs/dates.py`, in four columns of
`test_inputs` (migration f3a5c7d9e1b4: nullable, no rewrite).
- `recorded_at`: from the metadata (the first of `METADATA_KEYS`), else EXIF. The clock's time where it was recorded:
  no time zone, as cameras don't write one. For a folder input, its first image's (`input_folders.first_file`).
- Without it, the filter, its counts and the sort take `file_created_at`, else the first run in the project
  (`recorded_sql`): a rough date finds more than none. The page says how many are such estimates (`estimated`), and
  `recorded_at` stays what was read.
- `file_created_at`: the earliest of the file's creation and modification times, now or at an earlier check. A copy
  starts a new creation time and often keeps the modification time; saving a file does the reverse. The creation time is
  from `statx` (Python's `os.stat` doesn't have it on Linux); many network shares don't give it.
- `file_modified_at`: the file's mtime, an instant; its days are those of the viewer's time zone (`tz`). For a bucket's
  object, its upload date.
- `dates_checked_at`: null until the `input_dates` job read them, and again when the metadata changes. The job is
  scheduled on every server, every 15 minutes (`jobs/worker.py` `defaults()`): never-checked inputs first, the newest
  first, then those checked over 14 days ago. A file it can't read keeps the dates it had. A run doesn't wait for a file
  to be read, and existing inputs get dates without a migration that reads files.
- `GET /inputs?recorded=2025-03-01..2025-03-31&modified=...&tz=`, sorts `recorded` and `modified`, and `dates` next to
  the metadata facets: the inputs of each day, each date counted without its own filter, like metadata keys. The web app
  groups the days in bars (`webapp/src/inputs/dates.js`). ~0.2 s more per 100k inputs, cached with the facets.

`file_owner` (migration a9c1e3f5b7d2), for the sort `owner`: the name of the account that owns the input's file (a folder input's: the
folder itself). The same job reads it, from the same `stat`. A name, not a uid: SQL sorts by it, and a renamed account
is seen at the next check. `''`: the server can't tell (buckets, files it doesn't read); null: not looked yet, or the
account's name isn't known (never stored as a uid). The job tries those again, at most daily: it also fills the inputs it
had checked before the column existed, without reading their EXIF again.

### Not on the server (unreachable folders)

Servers that can't mount every folder (users' homes on an automounter, `/home` bind-mounted from a host where most
homes aren't mounted) listed thousands of inputs whose thumbnails said *File not found* or *Folder not readable*, never
marked missing (their folder isn't reachable, so they're unknown). They are now *not on the server*:
`InputFilters.reach` (`GET /inputs?unreachable=hide|show|only`, default `show` for scripts; the web app sends `hide`),
`offline` in the facets. An input is out of reach when its full path is absolute and
- under none of the folders the server reads (`input_files.server_folders()`: storage roots, locations, data folders,
  as configured and symlinks resolved, those `files.is_readable` accepts), or
- under a folder remembered unreachable (table `unreachable_folders`, migration a7c3e5f9b1d4: a row per folder, not
  per input: one thumbnail hides a whole unmounted home, one check shows it again),

and under none of the viewer's home folders (`QABOARD_HOME_FOLDERS`, default `/home/{user}`): users see their own.
Repository inputs (relative paths) never are. In SQL: `full_path LIKE ANY(array)` of a few prefixes, part of the
facets' cache key (the filters' JSON), so a folder found or back changes the key.
- Which folder (`Reachability.unreachable_folder`): the database missing → its first missing folder; the deepest
  existing folder empty → it (an empty mount point); the first missing folder when it's at or above the database, or
  right under a server folder (`/home/alice` under the storage root `/home`); otherwise the file is **missing**.
  That last rule changes one case: a folder deleted right under a storage root is now "not on the server", not
  "missing". Both are hidden.
- Remembered by the thumbnail endpoint (`unreachable` reason, with the folder) and "Check files". Forgotten when a
  file under it is found, when "Check files" starts (`forget_those_back`), and, without a write, each process looks at
  remembered folders again every `RECHECK_S` (60 s) before hiding anything with them.

## CLI and qaboard.yaml

```yaml
# qa/batches.yaml, a batch file that qaboard.yaml lists in inputs.batches
hard-cases:
  configurations: [base]
  collections:                         # or `collections: night/hard-cases@2`
    - night/hard-cases@2               # or night/hard-cases: the latest version when the batch starts
    - name: hdr/regression             # a mapping: the ref under `name`, then settings like inputs'
      configurations: [{gain: 2}]
      lsf: {memory: 16000}
  inputs:                              # optional
    - charts/slanted-edge.png
```

Collections have their own key, next to `inputs`: inside `inputs`, a mapping is always an input with its settings
(a folder named `collection` is an input). A collection mapping accepts `name`, `configurations` (`configuration`,
`configs`), `platform`, `type` and runner options (`lsf:`, `local:`...); anything else, like `database` or `globs`, is
a `BatchError` (a collection knows where its inputs are), as are a missing name and an empty `collections`. The
collections' runs come first, then the inputs'; without `inputs`, a batch runs only on its collections (not on the
whole database). `only`/`exclude` filter the collections' inputs too.

`qaboard/input_collections.py` (`qaboard.collections`, a lazy alias: a `collections.py` would shadow the standard library): `get(ref, project=None) -> Collection`
over `GET /collections/resolve`, with the server and credentials `qa` already uses. A `Collection` has `.version`,
`len()`, `.inputs`, and iterates over `CollectionInput` objects, not tuples, so that they can say more later (per-input
options, regions): `id`, `database`, `path`, `absolute_path`, `data` (`{}` unless the server sends one) and `region`
(None unless sent). `for item in collection: item.path` is the documented way. `iterators.py` (`parse_collections`)
expands a batch's collections into `(input_path, database)` like other inputs; a missing collection is an error like a
missing input, at the line of the collection in the batch file. The batch records which version it used in the run's data (`outputs.data`: `collection`, `collection_version`,
`collection_id`): `qa batch` sends them when it creates the runs (`qaboard/payloads.py` puts them in `data`, that the
server keeps as it is), with nothing on the runs' command lines, and nulls for runs of plain inputs: a run redone from
a plain input forgets the collection of before. `qa run` never sends them, so it can't erase them, whatever the runner
forwards of the environment. Left: a `qa run` of its own that updates a run a collection's batch made keeps saying
that collection. The run's own `RunContext.collection` is None: what runs on an input doesn't depend on which
collection listed it.
When the server lists a batch with the project's code (`qa batch --list`, a custom `iter_inputs`), that `qa` has no
token: the server resolves the refs of the batch files' `collections` keys first (`api/tuning.py` `collection_refs`) and gives them in a file (`QABOARD_RESOLVED_COLLECTIONS`).
`qa collections show <ref>` prints the inputs (for scripts).

Scripts do what the web app does (`docs/data-plan.md`, "The SDK"): `qaboard.inputs.find(only=, exclude=, search=,
folder=, database=)` pages `GET /inputs`, which filters: `only`/`exclude` are batch files' filters as SQL
(`input_collections.match_sql`, in `InputFilters` next to `meta`; `backend/integration_tests/test_input_filters.py`
checks on PostgreSQL that it keeps the inputs `iterators.match` keeps, for every form of filter. The answer's `matched` lists the filters applied: `find()` refuses a server that
ignores them, rather than return every input); `qaboard.collections.create(name, inputs, shared=False)`,
`save(collection, inputs)` / `Collection.save()` (the collection's version is the `base_version`: a 409 says to get
it again) and `.list()` (a module `__getattr__`: a `def list` would replace the builtin in the module). Inputs are
given by id or as objects with one. `CollectionInput.metadata` comes from `resolve?metadata=1`, and `absolute_path` is
the platform's path (`platform_path`: on Windows through `compat.linux_to_windows`), `database` and `path` staying the identity.

`qaboard/inputs.py` (`qaboard.inputs`): `add(paths, database=, project=, metadata=)` over `POST /inputs`, and
`qa inputs add <batches or paths>`, which adds the inputs `qa batch` would run on (same `iter_inputs`, so the same
databases and globs as the runs that use them later), without running, with what the entrypoint's `metadata()` says of
them, as runs send it (`--no-metadata`: without calling it). `qa --dryrun inputs add` lists them.

## Decisions

- **Creating collections, in this milestone: from the Inputs page's selection, and from the API.** Filtering on the
  Inputs page is a view you save: search, folder, database and "only inputs with runs", then "Select all N matching",
  and the version's notes record the filters. There is no separate page to create a collection from filters, edit a
  collection's filters, or sample/balance inputs (e.g. 100 per scene type across several collections): that page risked
  overbuilding before we know the workflows. Sampling and balancing belong to the SDK/API later (Python builds the
  list, `POST /collections` saves it); collections stay explicit lists of inputs, never stored queries.
- **Per-input options: "option C", for a later rollout, nothing to build now.** Facts about an input, true whatever
  runs on it (regions, mappings to its ground truth, calibration or sensor files), live on the collection member:
  `collection_members.region` (reserved, null now) and a `data` mapping later, exposed as `CollectionInput.region` and
  `.data`. How to run (runner options, configurations) stays in batch files, next to `collections:`, with per-input
  overrides there. A collection says *what* to run on, a batch *how*: the same collection runs with other settings in
  another batch, and no run setting hides in a collection's version.
- **Thumbnails: made once, kept on the server's own volume** (`backend/thumbnails.py` DiskCache, `QABOARD_THUMBNAILS_DIR`,
  capped by `QABOARD_THUMBNAILS_MAX_GB`, least recently used pruned first), every size; a hit is a file read (~20 µs,
  against ~150 ms to decode a 12 MP PNG). Inputs added with `POST /inputs` are warmed in the background (one decode at
  a time per process). Without a writable folder: made on request, the grid's sizes in Redis for a day. Never written
  next to inputs (read-only, others') nor on users' quotas. Left: warming inputs that runs record (they're decoded
  when first shown).
- **Sidecar files (e.g. `.imgprops` next to a `.raw`): known, not stored.** A collection lists the main files;
  sidecars stay where they are. QA-Board finds them when asked (`qaboard.input_collections.sidecars`), with patterns
  relative to the input's folder by input suffix: `{stem}.metadata.yaml` and `{stem}.yaml` by default, and a site's
  in `QABOARD_INPUT_SIDECARS` (site package or environment, read by `qa` and the server alike), e.g. SIRC's
  `{".raw": ["{stem}.imgprops", "{stem}/{stem}.cde"]}` (partial configurations). Exact names cost a stat each; globs
  are allowed but list a folder. `CollectionInput.sidecars` gives them to scripts, `GET /inputs/<id>` lists them
  (`sidecars`: `[{name, size, url}]`, `name` relative to the input's folder, each file checked like the file
  browser's, null when the server can't read the input) and the viewer shows them under "Files with it".
  No table, no scan: it gets more complicated only if collections were exposed as folders, sidecars versioned, or
  their content indexed as metadata for filters (the likely next step, at import or scan time).

## Web app

- Routes `/<project>/inputs` ("Inputs" in the project's navigation), `/<project>/collections` ("Collections", right
  after it, active on the list and on a collection's page) and `/<project>/collections/<id>`.
- An opened input's address says its path, not its id: `?input=night/street.png`, with its database when several of the project's
  have this path (`&in=/data/street`: `database` is the page's filter) and, in a collection, the region (`&region=x,y,w,h`). Without its
  database, and with several, people choose. Older links' ids still open. The rules, one place: `webapp/src/inputs/address.js`. An input that
  isn't in the list shown is one request, `GET /inputs/by-path`, on the index of paths.
- Inputs page: search box, folder breadcrumb + folder list (next level, with counts), database select, "Only inputs with
  runs" switch (on by default), sort; a virtualized thumbnail grid (TanStack Virtual if present, else windowing by
  rows) with the name under each thumbnail; click selects, shift/ctrl-click ranges, double-click or Enter opens the
  viewer; a selection bar: "Save as collection", "Add to collection".
- Select all matching: next to "Select all loaded" (Ctrl+A), when the filters match more inputs than are loaded,
  "Select all N matching", and once the loaded ones are all selected a banner like mail apps': "All 200 loaded inputs are
  selected. Select all 2,431 matching". It asks `GET /inputs?fields=id` and selects ids: the selection is a
  `Map(id → Input | null)` (`gridSelection.js`), the dialogs take `ids` (and the loaded `inputs` for their thumbnails),
  so nothing needs every Input loaded. Over 50,000 matches it is disabled and says to narrow the filters. Ctrl-click,
  Escape and Clear work as before; "Copy paths" needs the paths, so it is off until they're all loaded.
- Provenance: the dialogs prefill the version's notes with how the inputs were chosen, editable, e.g. `From Inputs:
  search "night", folder night/street, only inputs with runs — 212 inputs` (`selection_provenance` in `api.js`; "picked
  by hand" without Select all, "211 of the 212 matching" after unselecting some). Adding to a collection prefixes "Added N
  inputs." and says before saving how many are already in it. No new columns: it's the version's `notes`.
- Viewer: full screen, the image viewer on the input's file (or the thumbnail when the viewer can't read the format),
  arrows for previous/next, the runs that used it (links to the runs).
- Save as collection dialog: name (with the project prefix shown), description, the count; on 409 offers to open it.
- Collections page: search, "Show archived", pinned, favorites, then the project's by name prefix (folded like
  milestone groups), then each ancestor's, marked; each row: name, description, latest version, size, updated by/at,
  a favorite toggle. "New collection" explains that collections are made from inputs, with a link to the Inputs page.
- Collection page: breadcrumb back to Collections; header (name, version picker, created by/at, favorite star, pin menu, archive), tabs "Inputs",
  "Python", "Batch file" (code to copy). Editing: remove selected inputs, add from the Inputs tab, then "Save
  version N+1" with notes.
- Sidebar: one "Data" entry, with "Inputs" and "Collections" under it (collapsed: its submenu), and the pinned and favorite collections under it. The Inputs page keeps a
  quick picker (`CollectionsPanel.jsx`, like `milestones/MilestonesPanel.jsx`).
- First visit with no collections: an empty state saying what collections are for, with one action.
