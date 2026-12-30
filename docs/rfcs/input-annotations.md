# RFC: annotations of inputs, in sets

Status: step 1 built, December 2026. `docs/design/annotations.md` says how it works now.
Related: `docs/data-plan.md` ("Metadata and annotations: the hard part", "Annotation tools: host them"),
`docs/design/inputs-and-collections.md`, `docs/evals-and-reviews-plan.md`.

The data plan asks for an RFC before code. This is that RFC, scoped to what we want to ship next: **boxes, labels and
descriptions on inputs**, and **crops in collections**.

**Changed since the first version**, which planned one store of "facts" for annotations and metadata alike, a key and a
value each. Metadata is a property of the input and stays with it; annotations are what people and tools say on top of it.
So an annotation has named fields (labels, a description, a color, attributes), and nothing here moves metadata.

## What people need now
- Engineers mark where the problem is on an input: a box with a label or a note ("flare", "banding in the sky"),
  while looking at it in the Inputs viewer. Teams keep such boxes together and reuse them.
- Training and evaluation code reads crops: a collection whose members are an input plus a rectangle, so that
  `for item in collection: item.region` works.
- Nothing more in the web app: no polygons, masks, keypoints or labeling queues. Those stay in CVAT, Label Studio
  or FiftyOne, synced back later (data plan, "host them, don't rebuild them").

## Proposal

### Sets
A **set** is a named, owned list of annotations. It is the unit people share, filter on and pick from.

```
annotation_sets
  id, public_id
  project_id     null: seen from every project; else restricted to this one and its subprojects
  name           a path: "labels/pedestrians", "review/flare"; personal sets as in collections
  kind           everyone | project | personal
  shared         false: personal
  others_can_edit   everyone who sees it edits its annotations, not only its creator
  description, created_by, created_at, updated_at, archived_at
  unique names among the sets the same people see
```

- **Annotations are shared like the inputs they're about**, not like collections (what the first version did): who can open an
  input sees its sets from any project, unless they're restricted to a project or personal. Their creator edits them,
  and can let everyone who sees them do so. Details: `docs/design/annotations.md`, "Permissions".

### Annotations
An **annotation** says something about one input, in one set, optionally about a region of it.

```
annotations
  id
  set_id         FK annotation_sets
  input_id       FK test_inputs
  region         null for the whole input; else {type: bbox, x, y, w, h, image_width, image_height} in the input's pixels
  labels         a list of texts, maybe empty: ["flare", "night"]
  description    text
  color          null: its set's
  attributes     jsonb object: what a tool or a script says besides them, null without any
  method         manual | script | model:<name> | import:<tool>
  output_id      the run that wrote it, for script/model annotations
  created_by, created_at, updated_by, updated_at, version, deleted_at
annotation_changes     one row per change: annotation_id, version, action, before, after, by, at
```

- **A box is an annotation with a region**, and all its labels: people draw, move and delete boxes as one thing.
- **Coordinates are integers in the input's own pixels**, in the image as shown (EXIF orientation applied). The
  server records each input's full size when it decodes it for thumbnails; the web app converts from previews and
  refuses to draw when the size isn't known.
- **Regions are typed**: every region says its `type`, only `bbox` for now. An `interval` of a sound, `frames` of a
  video or a `span` of a text come later as new types with their own keys, in the same column: no migration, and
  clients skip the types they don't know. The type is also in the region runs get, which is part of their identity.
- **`attributes`**: what a tool or a script says besides them, any JSON
  (`{"occluded": true, "score": 0.9}`), so that imports from COCO or CVAT lose nothing. The web app keeps them.
- **History**: edits are optimistic (`version`, 409 when stale), deleting hides, and every change is kept with who
  and when.

### Views (reads)
- The Inputs viewer and run viewers show the sets of the input visible from the project, each toggleable. That is the view, made explicit in the UI.
- The Inputs page filters by set and by label, with counts (`?annotation_set=&label=&has_annotations=1`).

### Writes
A write always names its set ("Draw into: review/flare"). Never "edit what the view shows".

### Crops in collections
- `collection_members.region` (reserved since milestone 1) holds a region, and optionally the annotation it came from.
  An input with two boxes in a collection is two members.
- Saved from the viewer (select boxes, "Add to collection…") or from code; `item.region` in
  `qaboard.collections.get()`; batches pass it to runs as `context.annotation`.
- A member's region is copied at save time: collection versions stay immutable when the box later moves.

### API and SDK (step 1)
- `GET/POST/PATCH /annotation-sets`, `GET/POST /inputs/<id>/annotations`, `PATCH/DELETE /annotations/<id>`, `POST /annotations/<id>/restore`,
  `GET /annotations/<id>/history`, label autocomplete per set. Audited like every change.
- SDK: reading annotations and writing boxes from code (`qaboard.inputs.annotate(...)`) can follow; step 1 needs
  `item.region` only.

## Steps
1. **Boxes, labels, descriptions and crops** (this milestone): `annotation_sets`, `annotations` with regions, history, the viewer's
   box editor, Inputs filters, run viewers, regions in collections.
2. **Tools sync back** into sets named after their task (CVAT/COCO first), one direction.

## What exists already
A first version of step 1 was built before this RFC, with `annotation_groups` and `annotations` tables of the same
shape (groups = sets, an annotation = a box annotation with labels and fields), history, the editor, filters and crops.
It is renamed to `annotation_sets` / `annotations` as above, its team-edited groups become shared sets with collections'
permissions, before it is proposed for merging.

### Two kinds of crops
Export to a collection (commit page, `docs/design/export-to-collection.md`) can also cut regions out of runs'
images: those crops are **new files**, registered as new inputs with a lineage edge (`producer.region`). They are a
different thing from the crops above, which are **regions of an existing input** (`item.region`, no new file):
- a region member is the canonical crop of an input: training code reads the input and crops it, the input's annotations
  and size stay its own, and nothing is copied;
- an exported crop is derived data, for when the pixels must exist as a file (a tool that can't crop, an archive).
  It has no `item.region`: it *is* the region, and its lineage says where it came from.

## Decided in review
1. **Names**: `annotation_sets` and `annotations`. "Facts" said nothing to people.
2. **Team editing**: a set's creator edits it, or lets everyone who sees it edit it. No editor groups.
3. **One annotation per box**, with all its labels, rather than one per label sharing a region.
4. **Metadata stays with the input**: not in this store, so no base set.

Open: shared tags (data plan's open spot).

## Not doing
Polygons, masks, keypoints, labeling queues, two-way tool sync, snapshots of sets (until a collection needs to pin
one), a site-wide tag vocabulary.
