# Annotations, and crops in collections (milestone 2 of 5)

User stories, and what is still missing: `annotations-user-stories.md`.

Milestone 1 (`inputs-and-collections.md`) shipped the Inputs page, collections, their pages, the `collections:` key in
batch files and `qaboard.collections.get()`; the SDK then saved collections from code (`create`, `save`). This page is
the contract for milestone 2: rectangles on inputs, and collections of their regions (crops). What ships, the data
model, the API, and what waits.

## Where it fits: on top of inputs, in sets
**Metadata is a property of the input** (its size, its sensor, its white balance), and stays with it. **Annotations are what people and tools say on top**, each in exactly
one **set**, with a scope and a name. They are two stores: the first versions called both "facts" and planned one, but nobody could say what a fact was, and the
fields of one (labels, a region, who drew it) mean nothing for the other. Annotations are shared like the inputs they're about, not like collections. A set's
`kind` says who sees it:
- **everyone** (the default): who can open the input, from any project (`project_id` null);
- **project**: only seen from its project and those under it;
- **personal** (`shared` false): its creator's only.

Writes go to one set: the one they name, else the user's own; reads list the sets seen from a project. Annotations about the whole input have a null `region`: none is
written yet.

The web app says "annotations" and "boxes", and "sets" where it names the container ("Draw into: review/flare").

**QA-Board is not a labeling tool.** It keeps what a review needs: boxes, labels, a description and a color. No
polygons, masks, keypoints, tracking, model-assisted labeling or labelers' queues: those stay in CVAT, Label Studio or
FiftyOne, next to QA-Board (data plan, "Annotation tools: host them, don't rebuild them").

## What ships
- **Rectangles on inputs**, drawn and labelled in the Inputs viewer, saved in QA-Board's database, in **the input's own
  pixels, as the image is shown (EXIF orientation applied)**: `x, y, w, h`, kept to 1/100th of a pixel (datasets' boxes and models' aren't on whole pixels; those drawn are), `w, h > 0`, inside the image.
  Regions are typed (`type: bbox`, the only one for now): others, for sounds, videos or texts, need no migration.
  They show on the input and on every image made from it (runs' outputs), scaled from the input's size.
- **Sets**: every box is in one set, named like a path (`noise/flat-areas`). By default everyone who can open the input
  sees it, and only its creator edits it. The first box needs no set: it makes one, `<user name>/annotations`.
- **Editing with history**: move, resize, relabel, delete (hidden, never lost), restore. Every change is kept (who,
  when, before, after) and shown per annotation. Edits send the version they saw: 409 when someone changed it.
- **Labels, a description, a color**: one annotation per box, with all its `labels` (none is fine), because people draw, move and delete boxes as one thing. The description says why the box
  is there and what to look at. `attributes` is what tools and scripts say besides them, any JSON: the web app keeps it, and runs get it. Labels are autocompleted from the set's. How it was made: `manual`, `script`, `model:<name>`, `import`.
- **Search**: the Inputs page filters by set, label and "has annotations", with counts;
  thumbnails show how many boxes an input has in the sets shown.
- **External annotations alongside**: the read-only sources sites install (`backend/annotations.py`) show in the same
  panel, below QA-Board's sets.
- **In run viewers**: QA-Board's sets are layers over the run's input and outputs (read-only there), offered when
  the input has some the user sees (`GET /inputs/annotated` lists those inputs: one request per project, not one per run's viewer).
- **Crops in collections**: regions ticked in the panel are saved as a collection's members about a region of their
  input (`collection_members.region`, reserved since milestone 1). Collection pages show them cropped, scripts get
  `item.region`, batches give each crop's run its region (`RunContext.annotation`).

- **From Python**: `qaboard.annotations.find("dana/missed", labels="car")` lists the regions of sets, of some labels, on some files, like a collection's items:
  read them, or save them with `qaboard.collections.create()` or `save()`. In the batches QA-Board starts too: their tokens read annotations.

Waits: annotating from code, per-set rules (snapping, fixed sizes, allowed labels),
copying external annotations into a set, pins and favorites of sets (collections have them), exporting crops as files, `inputs.load()` and the training cache
(milestone 3). Masks, polygons, points: not planned (see above).

## Annotations in batches
Built in December 2026: `qaboard/run_annotations.py`.

- **`annotations: {sets, labels}` in a batch chooses what its runs receive**, not which inputs run: an input without any of these annotations runs too,
  with an empty list. Without this, a detector would never be measured on images that have nothing to find.
- **`context.annotations`**: the annotations of the run's input that the batch's filter kept, e.g. the ground truth and one's own, to compute a score at the end of `run()`.
- **`one_run_per: annotation`** in the batch makes a run per annotation; the default is `input`. Then `context.annotation`, singular, is the one the run is about, and
  `context.annotations` still has all of them: simulate a crop, then look at what else is there. Without it, `context.annotation` is `None`.
- **`context.annotation` replaces `context.input_region`**, with its labels, set and version next to its `region`. A region that a script made has a `region` only. We
  didn't keep the old name: nothing released has it.
- **What the batch asks is part of what makes a run another run, what the run got isn't.** `sets` and `labels` are in its parameters (`input_annotations`), next to the region
  it's about. We first decided that the labels would be too. But then, once someone corrects a label, running the batch again on the same commit would leave the old run next to the new one, and the batch
  would average scores against two ground truths. Instead, the run is done again in its place. Runs record what they got, `data.annotations` (100 at most) and `data.annotations_used`
  (`{version, digest, count}` of all), so `--action-on-existing skip` does again those whose annotations changed, and comparisons say when the reference's run had others (`annotations_changed`). They tell apart what someone changed (run the reference again), batches that ask for other sets, dates or labels
  (`asked`: the same reference run again changes nothing), and runs that got none (`only`). When the ids differ, like in a set imported again, annotations are matched by their content.
- **An automated search keeps the annotations it started with** (`_kept_or` in `qaboard/run_annotations.py`, a folder next to the search's log): all its evaluations have to be scored against the same.
  A tuning started by hand can't, so its analysis says when a test was scored against several.
- **Numbers against two ground truths aren't compared.** We first did, with a warning. But the same code then looks better or worse, and the gate blocked changes because someone had added a box. These pairs
  are now left out of averages, totals and relative gate rules, like regions redrawn since (`is_comparable` in `qaboard/matching.py`, `compared_run` in the web app), and the pages and the gate say how many.
  Limits on the values themselves (`min`, `max`) still count them. Running the reference again brings them back.
- **What counts as a change** is what a score depends on: the annotations' regions, their labels, their attributes (`occluded`, a score: scoring code reads them). Not their descriptions, colors, the order of the labels nor the set's name. For a run
  about a region, only those that overlap it. `annotations_used` has a `version`, of what the digest reads.
  It also has `sets`, the ids of the sets these come from, and `at`, when the server gave them (about 100 bytes, no request more): they aren't in the digest. Nor are the annotations' ids: the same boxes imported in another set are no change.
- **Names that only differ by their capitals are refused** for new sets and new names (`set_with_case`), whoever made the other. Checked by the API, not by an index: sets named so before it stay, and answer to their exact name.
- **Dates** (`labels/cars@2027-09-01`): the annotations as they were, read from their history (`annotation_changes`), never copied. Collections have versions, that someone saves; annotations change one by one, so a time is
  their version. `name_and_date` and `choose_sets` in `backend/inputs/annotations.py`, `annotations_then` in `annotation_catalog.py`:
  - *Only the past*, and a day is all of that day (UTC): a date that isn't over would give other annotations tomorrow. A date before the set was made is refused rather than empty: a wrong year would score against nothing.
  - *A name leads to the set it led to* (`annotation_set_names`, with `since` and `until`), a pattern to those that existed, not archived, with the name they had. A set named exactly wins over a pattern, whatever their dates.
  - *Cheap*: an annotation that didn't change since (`updated_at`) is read as it is, the others take one lookup in the index of the history. 5,000 of 20,000 annotations: 0.1 s without a date, 0.15 to 0.35 s with one.
  - The date is in the run's parameters, like the set's name: moving it makes other runs. The digest is of what they got, so two dates that give the same annotations compare.
- **`sets` is required**: everyone sees new sets by default, so with "all of them" a note that someone leaves on an image would change results.
- **Two annotations at the same place are two runs**: `input_region` has the annotation's id too, with `one_run_per: annotation`.
- **Personal sets count only when they're named**: with `noise/*`, the same batch would give other results to each person who starts it. The server chooses
  (`personal_sets: named`), as it knows all the sets.
- **`qa batch` asks once and gives each run its own** (`qa --annotations`: JSON, or a file when it's long, or compressed when the runner shares no folder), rather than each run asking: all
  runs of a batch use the same.
- **Runs done again** (*Redo*) get the annotations of now, but the one they're about stays as it was: its region is in the run's parameters.
- **Regions of a type this `qa` doesn't know stop the batch**, and so do annotations about a whole input, until runs can get them: scores without them would be wrong and look right. So **a key that narrows a region
  comes with a new type**: `angle` on a `bbox` would be read as the upright box by those who don't know it.
- **Scripts say what they use**: `start_run(annotations=...)` records them like a batch does. Without it, a score that changed because someone added a box looks like a regression: `find()` can't know which run it's for.
- A collection's members about a region are a run of their region, also with `one_run_per: annotation`.
- **Which files**: the endpoint finds a file's annotations however a run split its path between database and path: `/data` + `a/b.raw` is `/` + `data/a/b.raw`. It gives those of
  files the project never ran on to who could make the project see them (`runs.ingest`, `collections.write`): a first run needs its ground truth. Not files of a repository
  (a relative database), that are likely another's.

## The input's size
Annotations are in the input's pixels, but the Inputs viewer shows the server's preview (at most 1024 px) of formats
neither browsers nor an image server decode (raws, without an image server of the site: `webapp/src/inputs/pictures.js`). An image server's rendering
can be smaller too: it's converted the same way, and refused when it isn't shaped like the input. An earlier version saved rectangles drawn on a raw's preview in the preview's pixels. Now:
- **The server records each input's size** (`test_inputs.image_width`, `image_height`, nullable, no default) when it
  decodes the input for a thumbnail (`backend/thumbnails.py`, `on_size`): Pillow's header size before `draft()`, with
  the EXIF orientation applied (and the thumbnail transposed the same way); a video's frame size as browsers show it (`video_shown`: turned like phones say,
  with square pixels); site decoders say it
  with `image.info['qaboard_size'] = (width, height)` (`qaboard.thumbnails.from_pixels` sets it from the values).
  Missing (inputs decoded before): `GET /inputs/<id>/annotations` reads the header (`thumbnails.image_size`, no decode) when
  the user sees sets on it, or can draw (else it reads nothing), and a header that said nothing isn't read again for the same file version
  (`probes_failed`); for formats only a site decoder reads, the viewer's preview (≥ 512 px) is decoded once more, once
  per process and file version. `GET /inputs/<id>` answers what's recorded, and doesn't commit. Not
  audited: like missing files' marks, it records what the file is.
- Thumbnails now apply the EXIF orientation: `thumbnails.THUMBNAILS_VERSION` is in the disk cache's keys and the
  ETags, so that thumbnails made before don't mix with rotated ones. Videos' have a version of their own (`version_of`). The
  size recorded before for a phone's video is read again when a box says another one, or goes out of it (`size_for` in `api/inputs.py`).
- `Input` answers have `image_width`, `image_height`.
- The viewer shows big inputs with the image server's tiles only when `GET /inputs/<id>` says `tiles`: their pixels are
  stored upright (`thumbnails.is_upright`: reads the header, and the end of PNGs; kept per process and file version).
  Cantaloupe 5.0.8 doesn't mirror images (EXIF 2, 4, 5, 7), ignores the orientation of PNGs, and refuses some tiles of
  images on their side (6, 8): regions would be saved in other pixels than those browsers show. Others are downloaded whole.
- **The web app converts** rectangles drawn on a preview to the input's pixels (`to_input_pixels`), and never takes the
  preview's frame for the input's: without the input's size it doesn't draw or move on a preview, doesn't place
  annotations that don't say their size, and says why (`annotation_frame` in `useAnnotationEditor.js`). A preview of
  another shape than the input (a rotated photo's old cached thumbnail) is refused the same way. The panel states the
  frame: *In the input's pixels, 4000×3000: shown on its 1024×768 preview, scaled*.
- **The server refuses** a box (or a crop's region) sent with another size than the one it recorded
  (`image_size_mismatch`), and gives one sent without a size the input's. A moved box is checked the same way.

## Data model (migrations a6c8e0f2b4d6, b8d0f2a4c6e8, d2f4b6c8e0a3, e4a6c8d0f2b5, f6b8d0e2a4c7, a9c1e3f5b7d8)
```
annotation_sets
  id serial, public_id varchar(32) unique
  project_id    str null FK projects.id ON DELETE CASCADE   what it's restricted to; null: seen from every project
  name          str             "noise/flat-areas" (normalized like collections)
  visibility    str             everyone | project | personal: CHECK that shared and project_id agree
  shared        bool            false: personal, only created_by sees it
  editors       str             who edits its annotations, not the set: creator (the default) | everyone who sees it
  description   text
  color         str null        its boxes', when they don't have their own: "#e5484d" or a CSS name; null: automatic
  created_by    int FK users.id ON DELETE SET NULL, created_at, updated_at
  archived_at   timestamp null  hidden from lists and pickers; its annotations stay readable
  scope         str             whose names it's unique among: '' for the server's, 'ns/<namespace>' where inputs aren't shared by all
  unique (scope, name)

annotation_set_names            every name a set has or had: they all lead to it
  set_id FK ON DELETE CASCADE, scope, name, since, until
  until         timestamp null  when its creator gave the name to another set
  unique (scope, name) WHERE until IS NULL

annotations
  id bigserial, public_id varchar(32) unique
  set_id        int FK annotation_sets.id ON DELETE CASCADE
  input_id      int FK test_inputs.id ON DELETE CASCADE
  region        jsonb null      null: the whole input; a box: {type: bbox, x, y, w, h, image_width?, image_height?}, in the
                                input's pixels as shown, to 1/100th (the API checks them)
  labels        text[]          {} without any
  description   text            '' without one
  color         str null        null: its set's
  attributes    jsonb null      what tools and scripts say besides them: an object, null rather than empty
  method str, output_id FK outputs ON DELETE SET NULL (script/model)
  created_by, created_at, updated_by, updated_at
  deleted_at    timestamp null  deleted: hidden, kept with its history
  version       int             +1 per change
  external_id   str null        imported: what the file calls it, unique in the set for the input. imported_version: the version the import left (below)
  index (input_id) WHERE deleted_at IS NULL, (set_id, input_id), (output_id) WHERE NOT NULL

annotation_changes              the history: one row per change, never updated, no public id (never in a route)
  annotation_id FK ON DELETE CASCADE, version, action create|update|delete|restore, changed_by, changed_at,
  before, after: {region, labels, description, color, attributes, method}

test_inputs.image_width, image_height   int null   the input's size as shown (above)
collection_members.region               jsonb null (milestone 1's) {type: bbox, x, y, w, h, image_width, image_height, annotation?: {id, labels, ...}}
```
New tables, empty: no backfill. Public ids like every other object (`backend/public_ids.py` `TABLES`): sets and annotations
get theirs on insert; `annotation_set_id`, `set_id`, `annotation_id` are in `integer_ids.FOREIGN_KEYS`.

## Permissions
Annotations are shared like the inputs they're about. No new role. The rules are `sees`, `can_edit` and `can_share` in
`backend/inputs/annotations.py` (`VISIBLE` in `annotation_catalog.py` is the same in SQL):
- **See** a set: `project.read` on the project looked from, and the set is everyone's, or restricted to that project or a
  parent, or one's own. An input's annotations: only for inputs seen from that project (its runs, its collections).
- **Create a set**: anyone signed in who reads the project.
- **Edit its boxes** (add, move, relabel, delete, restore): its creator, everyone who sees it with `editors: everyone`, and server
  admins (e.g. when its creator left).
- **Change the set** (rename, describe, color, archive it, say who sees it and who edits its boxes): its creator, and server admins:
  letting others correct boxes isn't letting them archive the set for everybody. Only its creator makes it personal. Restricting a set doesn't
  change runs and collections that used its boxes: they have their copy. The web app says it, and who else annotated in it, before.
- **Names** are unique on the server (among the sets of a namespace, with `inputs.shared_by: namespace`), whoever sees the set, archived or not. They were unique among the sets the
  same people see, so a project and everyone could each have a `labels/cars`: a batch file that names it was then about one or two sets depending on who reads it, and widening a set could fail on
  a name its creator couldn't see. Now changing who sees a set never fails. The price: names are first come, first served, and someone learns that a set they don't see exists when they try
  its name. A taken one answers 409, with the set that has it when the caller sees it, else only that it's taken: not whose nor where.
- **Renaming** a set keeps its old names: they lead to it, so that batches and scripts go on, and nobody else can take them (its creator can give one to another set). Ids are the identity: names are what people write in YAML.
  Everything that takes a name takes a public id too. A name that looks like an id is a name.
- **What `everyone` learns**: a set that everyone sees, and that one can't edit, is only shown (its name, labels, authors) once it has annotations on inputs of the project looked from, and
  counted on those inputs only. Else anyone could read other teams' sets by trying ids or names.
- Names of sets, their projects and authors aren't hidden from who can open the input (`docs/todo/inputs.md`).
- Every request takes `project`, the project looked from (default: the one the set is restricted to; required for the
  others): a set of a parent project is written from a subproject without reading the parent. Projects the caller can't read answer like missing sets.
- Tokens change annotations with the `act` scope. Every change is audited (`annotation.create|update|delete|restore`,
  `annotation_set.create|update`), besides the history.

## API (under `/api/v1`, `backend/backend/openapi.yaml`)
Ids are integer or public ids.

| Method | Path | What |
|---|---|---|
| GET | `/annotation-sets?project=&archived=0` | `{sets: [Set], can_create, own_set_name}`: one's own, the project's, and everyone's that have annotations on its inputs, not all the server's. Counts (`count`, `inputs`, `elsewhere`, `changed_at`) only with `counts=1`, for the page of the sets: it's a scan of their annotations |
| POST | `/annotation-sets` `{project, name, description?, visibility?, editors?}` | 201 `Set`, 409 with the `set` that has the name, if one sees it |
| GET | `/annotation-sets/<id>?project=` | the set, with `annotators: [{user, count}]` |
| PATCH | `/annotation-sets/<id>` `{name?, description?, visibility?, editors?, archived?, project?}` | `visibility: project` restricts it to `project` |
| GET | `/annotation-sets/<id>/labels?q=&project=` | `{labels: [{label, count}]}` |
| GET | `/inputs/annotated?project=` | `{inputs: [public id]}` that have annotations, null over 10,000 |
| GET | `/inputs/<id>/annotations?project=&sets=` | `{annotations, sets (those with annotations, and their count, on this input), image_width, image_height}` |
| POST | `/annotations/find` `{project, sets?, labels?, inputs?, after?, limit?}` | `{annotations, sets, inputs, missing, renamed, at, next}`: those of many inputs, by page. Reads only |
| POST | `/inputs/<id>/annotations` `{set?, region, labels?, description?, color?, attributes?, method?, project?}` | 201 `Annotation` |
| POST | `/annotations/import` `{project, set, inputs: [{input, annotations}], method?, and a new set's visibility, color...}` | `{set, created, added, updated, deleted, unchanged, kept, kept_annotations, refused}`: see Imports |
| PATCH | `/annotations/<id>` `{version, region?, labels?, description?, color?, attributes?, project?}` | what isn't sent stays as it was. 409 `stale_version` with the current `annotation` |
| DELETE | `/annotations/<id>?version=&project=` | soft delete; `POST /annotations/<id>/restore` undoes it |
| GET | `/annotations/<id>/history?project=` | `{changes: [{version, action, changed_by, changed_at, before, after}]}` |
| GET | `/inputs?...&annotation_set=&label=&has_annotations=1` | filters; the metadata facets add `annotation_sets: [{id, public_id, name, count}]`, `labels`; Inputs have `annotations` |
| POST | `/collections`, `/collections/<id>/versions` `{inputs: [id or {input, region}], update_regions?}` | members about a region (crops) |
| GET | `/collections/<id>/changed-regions?version=` | its regions whose annotation changed since they were saved |

`Set`: `{id, public_id, project, name, visibility, editors, mine, description, color, color_index, created_by, created_at, archived, can_edit,
can_share, inherited, count?}`. `color_index`: which of the web app's colors the set has without one, the same everywhere. `Annotation`: `{id, public_id, set_id, set_public_id, input_id, input_public_id, region, labels, description, color,
attributes, method, output_id, created_by, created_at, updated_by, updated_at, version, can_edit}`: with `api.hide_integer_ids`,
`set_id` is the set's public id, like the set's `id`, so clients match them either way.
Limits: 10,000 annotations per input and set, 50 labels of ≤ 100 characters, descriptions of ≤ 10,000
characters, names ≤ 200. Colors: `#rgb`, `#rrggbb` or a CSS name.
Facets: the annotations' facets (`annotation_sets`, `labels`) are counted apart from the metadata's, each ignoring its own filter,
and cached by the annotations' generation (`annotations_changed`, one for the server: sets are seen from every project): a box drawn recounts
them when a project's page is opened next (55 ms for 30,000 inputs and 5,000 annotations), not the metadata facets. The metadata facets' cache key and version name the sets only when an annotations filter is
active (the sets seen are per user).

## Imports
Labels made elsewhere follow their file: `qaboard.annotations.save()`, `from_coco()` and `qa annotations import` (`qaboard/annotations.py`), on `POST /annotations/import`
(`plan_import` in `backend/inputs/annotation_imports.py` decides, without a database).
- **By input, whole**: each input comes with all its annotations. Those imported before and not there anymore are deleted, an empty list deletes them all; inputs that aren't sent aren't touched, so
  a dataset goes in parts.
- **What people did wins.** Each imported annotation remembers the version the import left (`imported_version`). When its version is another one, someone changed or deleted it: it's left alone and
  counted in `kept`. If they put back what the file says, it follows the file again. What people drew has no `external_id`: never touched.
- **Which is which: what an annotation says comes before its id** (`pair`). Tools number their boxes again at each export (CVAT's COCO files, from 1): one more box in the first image shifts all the next ones, and with ids first
  the corrections people made would go to other boxes. In this order: those that say what the last import said; those that say what people corrected them to; the same region with other labels; then the same id, for those that moved, unless ids
  were seen on other boxes. The new ids are saved without a new version. One that's kept, not in the file anymore, whose id another took is renamed `was:<id>`.
- **`external_id`** is the source's id. Without one, it's made of what the annotation says, so importing twice changes nothing, and one that moves is another one. A column rather than a key in
  `attributes`, that people can write: the unique index is what makes two imports at once safe, with a lock on the set.
- **Annotations that aren't valid are refused one by one**, the others are saved: one box out of its image shouldn't block 20,000.
- 10,000 annotations and 5,000 inputs per request: `save()` cuts what it's given. One audit event per request, not per annotation: each has its history.
- **By the set's name**, made if there's none (not when all the annotations are refused): a script needs no first step. Only who can edit the set imports into it.

## Crops in collections
- A member is `(input, region)`; `region` null is the whole input. The same input with two regions is two members;
  duplicates (same input, same x, y, w, h: the web app's `member_key`) are kept once. `clean_members`
  (`backend/inputs/collections.py`) validates regions (integers, inside the image when its size is known: the input's
  recorded size wins, as for boxes). A new version checks the crops it adds only: those of the version it starts from
  are kept as they were saved, so an input whose size changed since doesn't block new versions.
- A crop's `annotation` (the box it came from) must be a box on that input in a set the user sees from the project: it's
  stored by its public id (`region.annotation.id`). The region is a copy: versions stay immutable when the box later moves. So is what the box
  was: the server saves its labels, description, color (its own, else its set's), attributes, set and version with the region (`region.annotation`),
  from the box, never from the client: clients send `annotation: {id}`. Members saved before only have the `id`.
- **Regions that changed since**: the collection's page says which regions' annotations were moved, relabeled, described
  again or deleted (`GET /collections/<id>/changed-regions`, `changes_since` in `backend/inputs/annotations.py`), and saves them as they are
  now in one click, as a new version: `POST /collections/<id>/versions` with `update_regions: true`. Adding a region that's already there in an
  older state replaces it (`update_regions: [its annotation]`), instead of testing both places. Older versions never change.
- **What a version changed** of the one before (+1 −1, 2 changed) is counted when a collection's page asks (`catalog.version_changes`), for
  its latest versions when it's big: nothing is stored. The list of which is compared in the browser (`compare_members`).
- These are regions of an existing input (no new file). Crops cut out of runs' images by the commit page's export to a
  collection are new files, registered as new inputs with their lineage (`docs/rfcs/input-annotations.md`, "Two kinds of
  crops"): they have no `region`.
- `GET /collections/<id>/inputs` and `/collections/resolve` return `region`; in the SDK, `CollectionInput.region` is where it is, and
  `CollectionInput.annotation` which annotation it was: the same object as `context.annotation` and `run.annotation`.
- The web app keys members by `member_key` (`<id>@x,y,w,h`) for selection and editing, sends them back with
  `member_of` (`{input, region}`), and shows a crop by an SVG viewBox over the input's thumbnail (the 1024 px one when
  the region is small), clipped to the region: no server work, no new endpoint.
- **Runs**: `qa batch` gives a crop's run its region as the extra parameter `input_region` (`{type: 'bbox', x, y, w, h}`), read with
  `RunContext.annotation['region']`. Being a parameter, it makes another run (folder, identity on the server) than the whole
  input's or another region's, survives redo and runners. But it says what ran on, not how: it's left out of the settings
  that tell runs apart or that are tuned (nor `context.params`: code reads `context.annotation`), like `roi` and `view` (`is_hidden` in `webapp/src/configurations/tokens.js`, `HIDDEN_KEYS` in
  `qaboard/matching.py`). The lists of tuning parameters also leave out regions by their usual names, like the Tuning page (`describes_input`
  in `webapp/src/utils/runArea.js`).
- **From Python**, `qaboard.start_run(item)` with an item of a collection, or `start_run(input, region={x, y, w, h})`, makes the same run
  as `qa batch`: same parameter, same annotation. `run.region` has the region, `run.annotation` the annotation.
- **Code that never reads its region** runs on the whole input, under the region's name: `qa` says it, once per batch, in the run's log, and
  the web app on its card and page (`data.region_not_read`). `qaboard/region_use.py` says how it knows, and when it stays silent: when unsure.
- **Which annotations a run is about**: `qa batch` sends them with the collection (`RUN_DATA_FIELDS` in `qaboard/payloads.py`), and
  the run's answer has them: `data.annotations`, `[{id, set, project, labels, description, color, version, region: {type, ...}}]`, as the collection saved them, not as
  they are now. `set` is a name alone, `project` the set's, if it has one. One for a crop, a list for runs that use several later. Clients skip the types of regions they don't know.
  Not a parameter, and `run()` doesn't get it: everything
  `run()` can read is in the hash of the run's folder, and relabeling a box doesn't change its results.
- **Which version of a collection**: a batch's row on the commit page says `street-release@3`, linked, and "latest: @4" when there's a later one, for new and the
  reference (`webapp/src/inputs/RanOn.jsx`). The run's menu too.
- **What it's called**: its input, then its area: the labels, else the size and position (`area_label` in the same two files as
  `area_rank` below, tested on `tests/fixtures/area-labels.json`). Two areas of an input with the same labels get their size and position too.
- **On its images**, regions given in the input's pixels (sets, sites' annotations, `roi`) are moved by the crop's corner:
  `place_on_image` in `webapp/src/viewers/images/regionPlacement.js`. Code can also write the whole image: the image's size says which.
- **What its images show**: see "Layers" below. `view.images.annotations` in its configurations, its input's metadata or its `params` adds sets,
  or says `false` (`asked_images` in `viewers/images/askedView.js`, like the other keys of `view.images`). Room to grow: regions have a `type`,
  entries are mappings (a name is short for `{set: name}`), and web apps skip the types and entries they don't know, one by one.
- **Its reference run** is the same annotation's, even redrawn since: the comparison then says *area redrawn*, as the numbers
  are about two areas: they aren't compared. The run is neither worse nor better (its own section, *Not the same area*), its metrics show no change, and
  averages and counts of runs leave the pair out (`compared_run` in the web app, `is_other_area` in `qa mcp`, `compare_outputs`), like the gate. The same when one of the two runs never read its region (`data.region_not_read`):
  it ran on the whole input. Else (older collections, a set drawn again) the same box's, else none: it's a new area. Never the closest
  coordinates, nor the whole input's run. `area_rank` in `qaboard/matching.py` and `webapp/src/utils/runArea.js`, tested
  on `tests/fixtures/matching.json`.

## Layers: what run viewers show over images
Several at once, each on or off, in the image viewer's **Layers** menu (`webapp/src/image-viewer/layers.js`, its `layers` prop). What they are for a
run, and which show, is `webapp/src/viewers/images/runLayers.js`:
- **By default, what's about the run**: the annotations it used (`data.annotations`, without a request), the boxes it logged and its
  reference's (`qaboard.Image(boxes=)`, a layer per `group`). When it has none, `roi`. Sets of annotations and sites' sources are listed, off.
- **People's choices win**, over `view` too. They're for all the runs of the project at once, and stay (the preference `imageLayers`, by project,
  synced with the account). Kept by what the layer is (`used`, `logged:<group>`, `set:<public id>`, `ns:noise/`...), never by run or image, so a
  choice that shows nothing on an image does no harm: the list says 0. A namespace's choice covers the sets it gets later. The Inputs viewer,
  where people annotate, has its own choices (`annotationGroups`): everything shows there by default.
- **Links**: the page's copied link has the choices (`?layers=set:<id>~truth/objects,-logged-ref,-label:person`). Who opens it sees them, and what they change
  stays in the address: their own choices come back on any page without it, or with *Back to my own layers* (`viewers/images/layerChoices.js`).
- **Labels and scores** hidden (`label:person`, `score`) are in the same memory: the legend of the thumbnails and the Layers menu change the same thing, for
  all the runs, also in full screen. They filter every layer: a class hidden in the boxes and not in the ground truth reads as "missed".
- **Hidden is said, where the boxes would be**: what shows by default and that people turned off, and what the filters hide, over the thumbnails, on each one
  and over the image, with a click to show it (`hiddenRegions` in `image-viewer/layers.js`). A set that's off isn't "hidden": it's listed.
- **Colors hold**: a region's own; else its layer's; else, for an image with logged boxes in one group and nothing else, their label's. They depend on what the
  image has, never on what shows or is filtered. The new run's and the reference's boxes have the page's colors of sides: those of the group that is what the run
  found (by its name, `is_found`), the other groups have one per name. An automatic color only depends on the
  set (`color_index`), never on the others of the image, the project or those people see: one color everywhere, for everyone. Ten sets made in a row have ten
  colors that are easy to tell apart (`set_color` in `regionProviders.js`). Two sets can have the same: the line and the name remain, and people can choose one's. The swatch has the boxes' own color when they all have the same.
  **Lines**: solid for the new run, dashed for the reference, dotted for annotations.
- **On the run's own images**: boxes logged with an image also show on the run's output that is the same file, by its path or the hashes of the manifest
  (`viewers/media/loggedBoxes.js`), e.g. `output.png` when the code logs `qaboard.Image("output.png", boxes=)`. Never by the size: a flipped image, or another
  camera's, has the same. So an image logged from memory, that isn't the same bytes as the file, has its boxes in *Logged media* only.
- **On the cards**, the thumbnails of logged images draw the sets that are on, and the card says how many its input has ("3 sets of annotations"), which
  opens the same menu (`viewers/media/cardLayers.js`). Both ask the server through `useAnnotationLayers`.
- A set turned on doesn't ask the server for inputs that have none (`GET /inputs/annotated`).
- **Searches** (where the images differ) aren't layers: they find places to go to, one at a time, over the layers.
- Later, masks and other types: a region has a `type`, one place reads them (`drawn_region` in `regionProviders.js`), one draws them (`RegionOutlines`).

## Web app
- **The page of the sets** (`/<project>/annotations`, `AnnotationSetsPage.jsx`): one's own, then the others'. Who sees and edits a set changes in the list, and waits for the server's answer. The dialogs are the
  panel's (`annotationSetDialogs.jsx`).
- **Inputs viewer, Annotations panel**: sets (QA-Board's, then external sources' groups), toggles (theirs first, then
  the others', with who made them), "Draw into" with who sees and edits the set, "New set…", Draw (`R`: a drag draws wherever it starts), Add region, the selected box's rectangle, labels, description, color, history, delete with Undo, a copy of a
  box they can't edit into their set. The
  app's annotation (`src/inputs/annotations.js`) is a box with its labels, description and color, converted from and to annotations there;
  sets are "groups" in the code, like the image viewer's groups of regions.
  "Draw into" starts on the set drawn into last (the preference `annotationDrawInto`, by project, synced with the account).
- **Undo**: a drawing, a move, a new size, labels, a delete are undone by their message's Undo, or Ctrl+Z from the last one on the
  image shown (`useUndos` in `useAnnotations.js`). It's another change for the server: the history has both.
- **Ticked regions** (`picked.js`, `PickedRegions.jsx`) stay from image to image until they're cleared: saved as a collection or added
  to one, copied to the set drawn into, relabeled or deleted together, one Undo for all. A copy says what it's a copy of, in
  `value.attributes.copied_from` (`{id, set, by}`).
- **Archived sets** aren't drawn nor counted until people show them; creating a set with the name of one of theirs that's archived offers to bring it back.
- **Save as collection on the Inputs page**, filtered by a set or a label, asks what to save: the images, or their regions
  (`GET /inputs?fields=regions`, `ImagesOrRegions.jsx`).
- **The image viewer** (`src/image-viewer/`, standalone) has editable regions as an opt-in: `editableRegions`,
  `onRegionCreate/Change/Delete/Select`. Arrows nudge the selected editable region (saved after a pause); a drag saves a
  pending nudge first (`onDragStart`), so the nudge's save can't overwrite the drag. Its shortcuts help lists the
  editing keys only where regions can be edited.
- In the Inputs viewer, the arrows change inputs unless an *editable* annotation is selected.
- Optimistic changes (`useAnnotations.js`): one chain of requests per annotation; deleted annotations stay hidden
  even when an earlier change's answer arrives after the delete.
