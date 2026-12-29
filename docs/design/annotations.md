# Annotations, and crops in collections (milestone 2 of 5)

User stories, and what is still missing: `annotations-user-stories.md`.

Milestone 1 (`inputs-and-collections.md`) shipped the Inputs page, collections, their pages, the `collections:` key in
batch files and `qaboard.collections.get()`; the SDK then saved collections from code (`create`, `save`). This page is
the contract for milestone 2: rectangles on inputs, and collections of their regions (crops). What ships, the data
model, the API, and what waits.

## Where it fits: boxes are the first facts about inputs, in sets
`docs/data-plan.md` ("sets and views") decides that every fact about an input is written to exactly one **set**, with a
scope and a name, and read through views. `docs/rfcs/input-facts.md` fixes the store's shape, and this milestone is
its step 1: **boxes are facts with a region**, in `fact_sets`, so that metadata (step 2) moves into the same store
without moving the annotations again. Sets have collections' permissions:
- **personal** sets (`kind` personal, `shared` false): their creator's only, the default;
- **project** sets (`kind` project, `shared` true): shared by their creator with the project, seen from its
  subprojects, written by its developers (`collections.write`);
- **base** sets: step 2, for the project's runs' metadata (`kind` base), not created yet.

Writes always name their set (no "edit the merged value"); reads list the sets seen from a project, like the default
view of the plan. Facts about the whole input have a null `region`: none is written in step 1.

The web app says "annotations" and "boxes", and "sets" where it names the container ("Draw into: review/flare").

**QA-Board is not a labeling tool.** It keeps what a review needs: boxes, labels, and a note. No
polygons, masks, keypoints, tracking, model-assisted labeling or labelers' queues: those stay in CVAT, Label Studio or
FiftyOne, next to QA-Board (data plan, "Annotation tools: host them, don't rebuild them").

## What ships
- **Rectangles on inputs**, drawn and labelled in the Inputs viewer, saved in QA-Board's database, in **the input's own
  pixels, as the image is shown (EXIF orientation applied)**: `x, y, w, h`, integers, `w, h > 0`, inside the image.
  Regions are typed (`type: bbox`, the only one for now): others, for sounds, videos or texts, need no migration.
  They show on the input and on every image made from it (runs' outputs), scaled from the input's size.
- **Sets**: every box is in one set, named like collections (`review/flare`). A set belongs to a project (its
  subprojects see it); it's personal until its creator shares it with the project.
- **Editing with history**: move, resize, relabel, delete (hidden, never lost), restore. Every change is kept (who,
  when, before, after) and shown per annotation. Edits send the version they saw: 409 when someone changed it.
- **Labels and a note**: one fact per box: its main label in `key` (`''` for a box without labels), the other labels
  and a note in `value` (`{labels, note, attributes}`, null without any; `attributes`: what tools and scripts say, any JSON), because people draw, move and delete boxes as one
  thing. Labels are autocompleted from the set's. How it was made: `manual`, `script`, `model:<name>`, `import`.
- **Search**: the Inputs page filters by set, label (a key or a value's label) and "has annotations", with counts;
  thumbnails show how many boxes an input has in the sets shown.
- **External annotations alongside**: the read-only sources sites install (`backend/annotations.py`) show in the same
  panel, below QA-Board's sets.
- **In run viewers**: QA-Board's sets are region sets of the run's input and outputs (read-only there), offered when
  the project has sets the user sees (one request per project, not one per run's viewer).
- **Crops in collections**: rectangles picked in the panel are saved as a collection's members about a region of their
  input (`collection_members.region`, reserved since milestone 1). Collection pages show them cropped, scripts get
  `item.region`, batches give each crop's run its region (`RunContext.input_region`).

Waits: annotating from code (`qaboard.inputs.annotate()`), per-set rules (snapping, fixed sizes, allowed labels),
copying external annotations into a set, pins and favorites of sets (collections have them), exporting crops as files, `inputs.load()` and the training cache
(milestone 3). Masks, polygons, points: not planned (see above).

## The input's size
Annotations are in the input's pixels, but the Inputs viewer shows the server's preview (at most 1024 px) of formats
browsers don't decode (raws). An earlier version saved rectangles drawn on a raw's preview in the preview's pixels. Now:
- **The server records each input's size** (`test_inputs.image_width`, `image_height`, nullable, no default) when it
  decodes the input for a thumbnail (`backend/thumbnails.py`, `on_size`): Pillow's header size before `draft()`, with
  the EXIF orientation applied (and the thumbnail transposed the same way); a video's frame size; site decoders say it
  with `image.info['qaboard_size'] = (width, height)` (`qaboard.thumbnails.from_pixels` sets it from the values).
  Missing (inputs decoded before): `GET /inputs/<id>/facts` reads the header (`thumbnails.image_size`, no decode) when
  the user sees sets (else it reads nothing), and a header that said nothing isn't read again for the same file version
  (`probes_failed`); for formats only a site decoder reads, the viewer's preview (≥ 512 px) is decoded once more, once
  per process and file version. `GET /inputs/<id>` answers what's recorded: it doesn't read the file nor commit. Not
  audited: like missing files' marks, it records what the file is.
- Thumbnails now apply the EXIF orientation: `thumbnails.THUMBNAILS_VERSION` is in the disk cache's keys and the
  ETags, so that thumbnails made before don't mix with rotated ones.
- `Input` answers have `image_width`, `image_height`.
- **The web app converts** rectangles drawn on a preview to the input's pixels (`to_input_pixels`), and never takes the
  preview's frame for the input's: without the input's size it doesn't draw or move on a preview, doesn't place
  annotations that don't say their size, and says why (`annotation_frame` in `useAnnotationEditor.js`). A preview of
  another shape than the input (a rotated photo's old cached thumbnail) is refused the same way. The panel states the
  frame: *In the input's pixels, 4000×3000: shown on its 1024×768 preview, scaled*.
- **The server refuses** a box (or a crop's region) sent with another size than the one it recorded
  (`image_size_mismatch`), and gives one sent without a size the input's. A moved box is checked the same way.

## Data model (migration a6c8e0f2b4d6)
```
fact_sets
  id serial, public_id varchar(32) unique
  project_id    str FK projects.id ON DELETE CASCADE
  name          str             "review/flare" (normalized like collections), unique in the project, personal ones too
  kind          str             personal | project (| base, step 2): CHECK (kind = 'personal') = NOT shared
  shared        bool            false: personal, only created_by sees it and writes in it (the default)
  description   text
  created_by    int FK users.id ON DELETE SET NULL, created_at, updated_at
  archived_at   timestamp null  hidden from lists and pickers; its facts stay readable
  unique (project_id, name)

facts
  id bigserial, public_id varchar(32) unique
  set_id        int FK fact_sets.id ON DELETE CASCADE
  input_id      int FK test_inputs.id ON DELETE CASCADE
  region        jsonb null      null: the whole input; a box: {type: bbox, x, y, w, h, image_width?, image_height?}, integers in
                                the input's pixels as shown (the API checks them)
  key           text            a box's main label, '' without labels
  value         jsonb null      a box: {labels: [the others], note}, null without either
  method str, output_id FK outputs ON DELETE SET NULL (script/model)
  created_by, created_at, updated_by, updated_at
  deleted_at    timestamp null  deleted: hidden, kept with its history
  version       int             +1 per change
  index (input_id) WHERE deleted_at IS NULL, (set_id, input_id), (set_id, key), (output_id) WHERE NOT NULL

fact_changes              the history: one row per change, never updated, no public id (never in a route)
  fact_id FK ON DELETE CASCADE, version, action create|update|delete|restore, changed_by, changed_at,
  before, after: {region, key, value, method}

test_inputs.image_width, image_height   int null   the input's size as shown (above)
collection_members.region               jsonb null (milestone 1's) {type: bbox, x, y, w, h, image_width, image_height, fact?}
```
New tables, empty: no backfill. Public ids like every other object (`backend/public_ids.py` `TABLES`): sets and facts
get theirs on insert; `fact_set_id`, `set_id`, `fact_id` are in `integer_ids.FOREIGN_KEYS`.

## Permissions
Collections' model, no new permission:
- **See** a set: shared ones, `project.read` on the project looked from, its project or a subproject; personal ones
  only their creator. An input's facts: only for inputs seen from that project (its runs, its collections).
- **Create a set**: personal ones, anyone signed in who reads the project; shared ones, `collections.write`.
- **Write in a set** (add, move, relabel, delete, restore boxes), rename, describe, archive it: personal sets, their
  creator; shared ones, `collections.write` on its project (developers).
- **Share it, or make it personal again**: its creator only; sharing needs `collections.write`.
- Every request takes `project`, the project looked from (default: the set's): a set of a parent project is written
  from a subproject without reading the parent. Projects the caller can't read answer like missing sets.
- Tokens change facts with the `act` scope. Every change is audited (`fact.create|update|delete|restore`,
  `fact_set.create|update`), besides the history.

## API (under `/api/v1`, `backend/backend/openapi.yaml`)
Ids are integer or public ids.

| Method | Path | What |
|---|---|---|
| GET | `/fact-sets?project=&archived=0` | `{sets: [Set], can_create, can_share}`. No counts: counting every fact of every set per list was a scan |
| POST | `/fact-sets` `{project, name, description?, shared?}` | 201 `Set`, 409 if the name exists |
| PATCH | `/fact-sets/<id>` `{name?, description?, shared?, archived?, project?}` | |
| GET | `/fact-sets/<id>/labels?q=&project=` | `{labels: [{label, count}]}`: keys and value's labels |
| GET | `/inputs/<id>/facts?project=&sets=` | `{facts, sets (with count on this input), image_width, image_height}` |
| POST | `/inputs/<id>/facts` `{set, region, key?, value?, method?, project?}` | 201 `Fact` |
| PATCH | `/facts/<id>` `{version, region?, key?, value?, project?}` | 409 `stale_version` with the current `fact` |
| DELETE | `/facts/<id>?version=&project=` | soft delete; `POST /facts/<id>/restore` undoes it |
| GET | `/facts/<id>/history?project=` | `{changes: [{version, action, changed_by, changed_at, before, after}]}` |
| GET | `/inputs?...&fact_set=&label=&has_facts=1` | filters; the metadata facets add `fact_sets: [{id, public_id, name, count}]`, `labels`; Inputs have `facts` |
| POST | `/collections`, `/collections/<id>/versions` `{inputs: [id or {input, region}]}` | members about a region (crops) |

`Set`: `{id, public_id, project, name, kind, shared, mine, description, created_by, created_at, archived, can_edit,
inherited, count?}`. `Fact`: `{id, public_id, set_id, set_public_id, input_id, input_public_id, region, key, value,
method, output_id, created_by, created_at, updated_by, updated_at, version, can_edit}`: with `api.hide_integer_ids`,
`set_id` is the set's public id, like the set's `id`, so clients match them either way.
Limits: 10,000 facts per input and set, 50 labels (the key included) of ≤ 100 characters, notes of ≤ 10,000
characters, names ≤ 200. `value` has `labels` and `note` only in step 1.
Facets: the facts' facets (`fact_sets`, `labels`) are counted apart from the metadata's, each ignoring its own filter,
and cached by the generation of their sets' projects (`facts_changed`, per project): a box drawn doesn't recount the
metadata facets of every project. The metadata facets' cache key and version name the sets only when a facts filter is
active (the sets seen are per user).

## Crops in collections
- A member is `(input, region)`; `region` null is the whole input. The same input with two regions is two members;
  duplicates (same input, same x, y, w, h: the web app's `member_key`) are kept once. `clean_members`
  (`backend/inputs/collections.py`) validates regions (integers, inside the image when its size is known: the input's
  recorded size wins, as for boxes). A new version checks the crops it adds only: those of the version it starts from
  are kept as they were saved, so an input whose size changed since doesn't block new versions.
- A crop's `fact` (the box it came from) must be a box on that input in a set the user sees from the project: it's
  stored by its public id. The region is a copy: versions stay immutable when the box later moves. So is what the box
  was: the server saves its labels, its set and its version with the region (`region.annotation`, `{labels, set, project, version}`),
  from the box, never from the client. Members saved before only have `fact`.
- These are regions of an existing input (no new file). Crops cut out of runs' images by the commit page's export to a
  collection are new files, registered as new inputs with their lineage (`docs/rfcs/input-facts.md`, "Two kinds of
  crops"): they have no `region`.
- `GET /collections/<id>/inputs` and `/collections/resolve` return `region`; the SDK's `CollectionInput.region` has it.
- The web app keys members by `member_key` (`<id>@x,y,w,h`) for selection and editing, sends them back with
  `member_of` (`{input, region}`), and shows a crop by an SVG viewBox over the input's thumbnail (the 1024 px one when
  the region is small), clipped to the region: no server work, no new endpoint.
- **Runs**: `qa batch` gives a crop's run its region as the extra parameter `input_region` (`{type: 'bbox', x, y, w, h}`), read with
  `RunContext.input_region`. Being a parameter, it makes another run (folder, identity on the server) than the whole
  input's or another region's, survives redo and runners. But it says what ran on, not how: it's left out of the settings
  that tell runs apart or that are tuned, like `roi` and `view` (`is_hidden` in `webapp/src/configurations/tokens.js`, `HIDDEN_KEYS` in
  `qaboard/matching.py`). The lists of tuning parameters also leave out regions by their usual names, like the Tuning page (`describes_input`
  in `webapp/src/utils/runArea.js`).
- **Which annotations a run is about**: `qa batch` sends them with the collection (`RUN_DATA_FIELDS` in `qaboard/payloads.py`), and
  the run's answer has them: `data.annotations`, `[{id, set, project, labels, version, region: {type, ...}}]`, as the collection saved them, not as
  they are now. `set` is a name alone, `project` the set's, if it has one. One for a crop, a list for runs that use several later. Clients skip the types of regions they don't know.
  Not a parameter, and `run()` doesn't get it: everything
  `run()` can read is in the hash of the run's folder, and relabeling a box doesn't change its results.
- **What it's called**: its input, then its area: the labels, else the size and position (`area_label` in the same two files as
  `area_rank` below, tested on `tests/fixtures/area-labels.json`). Two areas of an input with the same labels get their size and position too.
- **On its images**, regions given in the input's pixels (sets, sites' annotations, `roi`) are moved by the crop's corner:
  `place_on_image` in `webapp/src/viewers/images/regionPlacement.js`. Code can also write the whole image: the image's size says which.
- **What its images open on**: `data.annotations`, without a request, not the whole sets. `view.images.annotations` in its configurations, its
  input's metadata or its `params` adds sets, or says `false` (`asked_images` in `viewers/images/askedView.js`, like the other keys of
  `view.images`; `run_annotations` in `regionProviders.js`). Room to grow: regions have a `type`, entries are mappings (a name is short
  for `{set: name}`), and web apps skip the types and entries they don't know, one by one.
- **Its reference run** is the same annotation's, even redrawn since: the comparison then says *area redrawn*, as the numbers
  are about two areas. Else (older collections, a set drawn again) the same box's, else none: it's a new area. Never the closest
  coordinates, nor the whole input's run. `area_rank` in `qaboard/matching.py` and `webapp/src/utils/runArea.js`, tested
  on `tests/fixtures/matching.json`.

## Web app
- **Inputs viewer, Annotations panel**: sets (QA-Board's, then external sources' groups), toggles, "Draw into" with
  "New set…", Draw (`R`), Add rectangle, the selected box's rectangle, labels, note, history, delete with Undo. The
  app's annotation (`src/inputs/annotations.js`) is a box with its labels and note, converted from and to facts there;
  sets are "groups" in the code, like the image viewer's groups of regions.
  Picked rectangles: **Save as collection** / **Add to collection…** (crops).
- **The image viewer** (`src/image-viewer/`, standalone) has editable regions as an opt-in: `editableRegions`,
  `onRegionCreate/Change/Delete/Select`. Arrows nudge the selected editable region (saved after a pause); a drag saves a
  pending nudge first (`onDragStart`), so the nudge's save can't overwrite the drag. Its shortcuts help lists the
  editing keys only where regions can be edited.
- In the Inputs viewer, the arrows change inputs unless an *editable* annotation is selected.
- Optimistic changes (`useAnnotations.js`): one chain of requests per annotation; deleted annotations stay hidden
  even when an earlier change's answer arrives after the delete.
