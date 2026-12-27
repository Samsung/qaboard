# Export runs' outputs to a collection

Status: built, December 2026. Plan of record: `docs/data-plan.md` (QA-Board is a catalog; derived data is made by
code and registered back as inputs, with a lineage edge). Inputs and collections: `docs/design/inputs-and-collections.md`.

## The need
People pick runs on the commit page (a batch, filtered), choose which of their files to keep (`*.png`, `*_gt.raw`,
crops of regions) and keep them as a collection that later batches and scripts use: a simulator's outputs (flat
maps, ground truth) become a training set; a reviewed batch's crops become a regression set.

## What it is
The commit page's **Export** dialog gets a **Save as a collection** step. The export runs as today (same names,
crops, folders, `0.export.csv`), then the server:
1. registers each exported file as an input: `database` = the export's folder, `path` = the file's path in it
   (`input_catalog.add_inputs`, so the scope rules of `docs/design/input-identity.md` apply, and the inputs are in the
   project's Inputs page, `runs = 0` like `qa inputs add`);
2. records a **lineage edge** per file: the file was made from the run's input, by the run;
3. creates the collection, version 1, its inputs in the export's order, the provenance in the version's notes.

QA-Board doesn't receive or make the files: the export copies runs' files the user can read, as the user, into a
folder they chose (or a new one), on their quota, exactly as exports did. The files are ordinary files; the catalog
records where they are and where they came from.

## Decisions
- **One request**, `POST /api/v1/exports` with `collection: {name, description?, notes?, shared?}`, not a follow-up
  endpoint fed by the export's result. The server has the list of what it wrote, with each file's run, input and
  region, in memory. A follow-up would trust either the client or `0.export.json`, in a folder everyone can write
  in: lineage would be forgeable. The preview (`/exports/preview`) checks the collection the same way
  (`collection_check`), so the dialog says "name taken" or "too many files" before anything is written. The
  dialog's preview sends `collection: {}`, without the name, description or notes, so that typing them doesn't plan
  the export again: the name is checked apart (`GET /collections/name-check`, a single query).
- **Folders of the server only.** Zips, the project's bucket and team machines (`export_destinations`) write files
  the server doesn't keep a path to: their endpoints refuse `collection` (400, `collection_needs_folder`, in
  `read_request`, before anything is planned), and the dialog shows the collection step only for folders. Where the
  server offers no folders, `POST /exports` itself is refused (`refused_offer`).
- **Copies only.** Links (hard or symbolic) are the runs' own files: they break, or change, when runs are cleaned up,
  redone or moved to a bucket. With a collection, `type` must be `copy` (400 otherwise); the dialog switches to
  copies and says why (and remembers the user's own choice for the next export). Crops are new files anyway; files of
  buckets are downloaded. An export of copies never counts a link to the run's file already at the destination (an
  earlier export of links into the folder) as exported: in QA-Board's exports' folders it replaces it with a copy,
  elsewhere it's an error. And `save` refuses (`not_copies`) any file that is a symbolic link, or the same inode as
  its run's file.
- **Never into files that are there.** Re-exporting into a folder replaces files (in QA-Board's exports' folders),
  and earlier collections' immutable versions point at them. With a collection, the export refuses (409
  `files_exist`, said by the preview) when any of its files is already in the folder: export into a new folder.
- **Permission: `collections.write`** on the project (developers), whether the collection is personal or shared:
  registering inputs puts them in the project's Inputs page, like `POST /inputs`. `shared` only says who sees the
  collection (Only me / Everyone on the project, as in the collections' save dialog). The dialog's switch is off,
  with why, unless `GET /collections` says `can_share` (which is `collections.write`). A name taken by someone else's
  personal collection is said to be taken, not by which (as `POST /collections` answers).
- **Failures don't lose files.** Registration and the collection are one transaction, after the files are written
  and the export recorded. If it fails (name taken meanwhile, a database error), it rolls back, and the answer has
  `collection: {error, reason}`: the files and `0.export.csv` stay, the dialog says so, and `qa inputs add` can
  register them later. A collection never refers to files that weren't written: only exported files are registered
  (skipped and failed ones aren't).
- **Lineage is a table, not metadata**: `input_edges`, the one `docs/data-plan.md` planned, so that the SDK's
  `derived_from` (later) writes the same thing. No graph view, no invalidation, no recomputation.
- **Facts aren't copied.** The new inputs get no metadata from their source: a crop or a ground truth map isn't the
  capture, and metadata is shared JSON (data-plan, "Metadata"). Scripts read the source's through the edge.

## Data model
```
input_edges                      migration e7b3d9f1a5c2 (on 9d1e4c7a2b35)
  id               serial
  child_input_id   int  FK test_inputs  ON DELETE CASCADE   index
  parent_input_id  int  FK test_inputs  ON DELETE SET NULL  index, null: made from no input (a run's own output)
  output_id        int  FK outputs      ON DELETE SET NULL  partial index (NOT NULL), null: not made by a run
  producer         jsonb   what made it: {output, batch, commit, project, configurations, file, region, side, export}
  created_by       int  FK users ON DELETE SET NULL
  created_at       timestamp
```
`producer` keeps what the run was when the edge was written (batch, commit, configurations, the file's path in the
run, the region of a crop: `{name, crop: "x,y,w,h"}` in the source's pixels, and the export: `{public_id, folder,
name}`), so the edge says something after the run is deleted (`output_id` then null). It is served as is, and
`integer_ids.scrub` doesn't look into it: it holds public ids only (the run's `output`, the export's `public_id`).
Edges are unique per (child, parent, run, file and region in the run), whatever the export: an export of the same
file to the same path (its file deleted meanwhile) adds no edge. When an export writes a child, the edges earlier
exports wrote for it that differ (another run's file at that path) are deleted (`record_edges(replace_exports=True)`).

## API
- `POST /api/v1/exports[/preview]`: `collection: {name, description?, notes?, shared?}`. The preview answers
  `collection_check: {name, ref, error, reason}` (`reason`: `name_taken`, `links_break`, `files_exist`,
  `too_many_files`, `invalid_name`, `forbidden`; without `name`, all but the name is checked). The export answers `collection: {id, public_id, name, ref, version, size, url}` or
  `collection: {error, reason}`, and `nb_registered`. Empty `notes`: the server writes the provenance (commit,
  batch, filter, pattern, crops, folder).
- `GET /api/v1/inputs/<id>?project=` adds `made_from: [{input, run, producer, created_at}]` and
  `used_to_make: {count, inputs: [first 5]}`. A run (and its input and producer) of a project the user can't read is
  `{hidden: true}`. `used_to_make` counts the inputs made from it that the project sees.
- `GET /api/v1/inputs?origin=runs`: inputs made from runs (an edge with a run, or from an export: its run may be
  deleted since, Made from still shows it). The facets count them (`from_runs`), whatever `origin` is.
- `GET /api/v1/collections/name-check?project=&name=`: `{name, ref, available, error, reason}`, for the dialog.
- Audit: `collection.from_export` (project's history), with the folder, the counts and the collection.

## Web app
- Export dialog: a **Save as a collection** switch under *Where*: name with the project prefix, description, notes
  prefilled with the provenance (editable), Only me / Everyone on the project. On, it switches to copies (Links is
  disabled, with why). The preview shows the collection's problems; the result links to the collection, or says
  what failed and that the files are there.
- Inputs viewer: **Made from** (the source input, the run on the commit page, the file and region) and **Used to
  make** (count, the first few).
- Inputs page: an **Origin** filter, "From runs", with its count.

## Left
- `qaboard.inputs.add(..., derived_from=)` (SDK): the table is ready; the endpoint needs to accept edges with a
  check that the user reads the parent (and the run). Not built.
- Deleting an export (Storage usage → Exports) deletes the collection's files: its inputs are then found missing
  (`docs/design/inputs-and-collections.md`, "Missing files"). Storage usage doesn't warn yet that an export backs a
  collection (`docs/todo/inputs.md`).
- Adding exported files to an existing collection (a new version), and a version per later export of the same batch.
- Edges from runs' outputs registered by code (`qa`/SDK registering a run's output as an input) use the same table.
