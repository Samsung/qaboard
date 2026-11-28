# Plan: data management (inputs, collections, annotations, lineage)

Status: working plan, November 2026, to be owned by whoever leads this work stream. It says where the boundary of
QA-Board is, what exists, what is missing, and the order to build in. It decides little about annotations on
purpose: only the two things that are expensive to change later (namespaces, and where they are stored).
What shipped is described in `docs/design/inputs-and-collections.md` (rollout 1); its known problems are in
`docs/warts.md` ("Inputs and collections").

## Words
- **Data** is the area: the sidebar's entry, the docs' section, this plan. Inputs, collections, and later
  annotations and imports are pages of it.
- **Input** stays the unit: what a run runs on. `inputs:` in qaboard.yaml and batch files, `qa inputs`,
  `qaboard.inputs`, `/api/v1/inputs` and the tables don't change name. Renaming them to "data" would break every
  project's files for a word that is less precise ("a data"?).
- **Collection**: a named, versioned list of inputs. Not "dataset": collections are lists of references, and
  "dataset" promises that we hold the files.

## The boundary: a catalog, not a store, not a pipeline
QA-Board **knows about** data; it doesn't **hold** it and doesn't **make** it.

| | In QA-Board | Stays with the project / MLOps code |
|---|---|---|
| Files | Where they are (`database` + `path`), what they looked like when registered (size, mtime, later a hash), thumbnails | The bytes, their folders, moving and deleting them |
| Facts about an input (true whatever code runs on it) | Metadata, tags, annotations, regions, who registered it | Parsing proprietary sidecars (a plugin or the project's `metadata()`) |
| Sets | Collections, their versions, who uses them | Sampling and balancing logic (a script, saved with the SDK) |
| Derived data | The **edge**: "input B was made from input A by this code, these parameters" | Making B, caching it, invalidating the cache |
| Limits | Counting what is registered, per project and per person; quotas on what QA-Board itself stores | Quotas of the filesystem the data is on |

The test for a feature: **is it a fact about the data, or a function of code and parameters?** Facts go in the
catalog. Functions go in the pipeline, and their results come back as registered inputs with an edge to their
sources. Two cases that look alike and aren't:

- **A crop is a region, not a file.** `(input, region)` needs no new file, no cache and no pipeline: it is an
  annotation that a collection member points to (`collection_members.region` is reserved for it), and the run gets it
  as `item.region`. This belongs in QA-Board, and it is cheap.
- **A post-processed image is a file someone's code made.** Demosaiced, denoised, resized, re-encoded: it depends
  on code and parameters, so the pipeline makes and caches it, then registers it
  (`qaboard.inputs.add(..., derived_from=[...])`, below). QA-Board shows the edge and nothing more. If we cache
  here, we rebuild DVC/Pachyderm badly, and every project's preprocessing is different.

`docs/dag-pipelines-proposal.md` (batches that depend on batches) is the other half of the same question, for
*outputs*; a run's output registered as an input is where the two meet. Design the edge once, with tuning sessions'
lineage (`docs/enterprise-roadmap-proposal.md`, "Data management" item 3).

## What exists, and what is missing
| Need | Today | Gap |
|---|---|---|
| Inputs known before any run | `qa inputs add <batch or paths>`, `qaboard.inputs.add(paths, database=, metadata=)`, `POST /inputs` | No folder sync, no record of who registered, nothing about the file itself (size, mtime, hash), no way to remove one from a project |
| Metadata | Sent by runs (the entrypoint's `metadata()`) or at registration; filters and histograms in the web app | Global per input, any project's developer overwrites it for all (warts); runs *replace* it |
| Find inputs from code | The web app's filters; `GET /inputs` | **No SDK**: `qaboard.inputs.find()` doesn't exist |
| Collections from code | `qaboard.collections.get(ref)`, `collections:` in batches, `qa collections show` | **Read-only SDK**: creating one or saving a version is HTTP by hand. Items carry no metadata. Paths aren't mapped on Windows |
| Collections as folders | Nothing | See "Collections as folders" |
| Annotations | `region` reserved on members | Everything: see "Annotations" |
| Lineage | A run records the collection version it ran on | No edge between inputs |
| Ownership, quotas | Collections have a creator. Storage usage and quotas exist for *runs' outputs* | Inputs have no owner; nothing is counted |
| Docs | A user-guide page, a section in the batches page | No page for the whole lifecycle (added with this plan: `website/docs/data-lifecycle.mdx`) |

**Is the collections API good enough?** The model is: immutable versions, members referenced by id, one `resolve`
endpoint for the CLI, objects rather than tuples in Python. Keep it. What is not good enough is that the web app can
do more than the SDK, the opposite of what an "SDK first" area needs. Before any new feature:

1. `qaboard.inputs.find(project=, q=, folder=, meta={...})` → the same filters as the page, an iterator of inputs
   with their metadata.
2. `qaboard.collections.create(name, inputs, description=, shared=False)` and `collection.save(inputs, notes=)`
   (new version, `base_version` checked), `collections.list()`. Sampling and balancing then need no feature: it is
   Python between `find()` and `create()`.
3. Items with their metadata (`item.metadata`; `resolve` sends only `{id, database, path}`), so that scripts don't
   query twice, and `item.local_path`: the path on *this* machine, through the site's path mappings
   (`qaboard/compat.py` has them; `absolute_path` is the Linux path, wrong on Windows).
4. `qa collections create/save` over the same functions, for shell scripts and agents; the same tools in `qa mcp`.

Not needed: stored queries ("smart collections"; the version's notes already record the filters), splits as a
feature (`faces/train`, `faces/val` are names), diffs between versions in the API (two `get()` and a set difference).

## Registering data: sync, not upload
"Upload tools" splits into two different products. Build the first; be careful with the second.

**1. Register in place (build).** `qa inputs sync <folder> [--glob] [--metadata-from sidecars]`: scans, registers what
is new (paths, size, mtime, sidecar metadata), reports what disappeared, idempotent, safe in cron or at the end of
a capture script. The same as `qaboard.inputs.sync()`. It needs no new server concept: it is `POST /inputs` in
batches plus two columns (below). This is what serves people whose data is already on shared storage, which is
the case we said we support.

**2. Send files to the server (only on demand, and say what it is).** Someone whose images are on a laptop can't
be served by registration. Accepting their files *is* taking ownership of bytes, whatever we call it. If we do it:
one **inbox per project**, a folder under a storage location QA-Board already manages (`backend/locations.py`),
filled with the existing upload protocol (one `PUT` per file, `docs/design/ingest-upload-sdk.md`), counted by the
existing storage usage and quotas, with the uploader as owner. No folders to organize, no moves, no sharing rules
of its own: files land, get registered, and are inputs like the others. That is a bounded commitment. A general
"upload your datasets to QA-Board" is the rabbit hole.

**What quotas can honestly mean.** For data registered in place we can *count* (inputs and bytes per project and
per registrant) and show it next to runs' storage usage; we can't *enforce*, the filesystem isn't ours. Enforced
quotas exist only for what we store: the inbox and thumbnails. If the attraction of managing inputs is quotas,
that is an argument for the inbox, and it should be made explicitly, not arrive through the back door.

**Columns to add now** (cheap, and everything later leans on them):
- `input_projects.added_by`, `added_at`: who registered an input in a project. Ownership starts here.
- `test_inputs.size`, `mtime`, and a nullable `content_hash`: sent by the client that sees the file (the server may
  not). They let us say "this file changed since the collection's version was saved" or "is gone", find the same
  file under two paths, and later share collections between sites. Hashing is opt-in (`--hash`), never on the hot
  path.

## Collections as folders
The request: use a collection like a folder, without copies, ideally read-only, on Linux and Windows, as easy as
FiftyOne and not as annoying as DVC.

What makes FiftyOne easy is that there is **no filesystem trick**: a dataset is paths in a database, you iterate
it, and you `export()` when a tool wants a folder. What makes DVC annoying is that the folder *is* the interface:
pointer files in git, a `pull` before anything works, a second copy in a cache. We are already on FiftyOne's side
(`for item in qaboard.collections.get(ref)`). So: keep the list as the interface, and make folders an export.

| Option | Linux | Windows | Read-only | Verdict |
|---|---|---|---|---|
| **Link farm made by the client**: `qa collections export ref dir` writes symlinks + a manifest | Works everywhere the data is mounted | Symlinks need Developer Mode or admin, and links to network shares are off by default: fall back to the manifest or copies | No: a link has the target's permissions | **Build this.** ~150 lines, no server change |
| Hard links | Same filesystem only, so almost never (data and home are different mounts) | Same volume only | No, and worse: the owner can no longer free the space by deleting | No |
| **Tree published by the server** on shared storage: `<root>/<project>/<collection>/@2/`, exported read-only over NFS/SMB | Just a path | Just a share (the file server resolves the links, with admin setup) | **Yes**, by the export | Second step, per site, only if the export isn't enough |
| FUSE mount (`qa mount`) | Needs fusermount: fine on workstations, not on LSF hosts or in most containers | Needs WinFsp installed | Yes | No: an install and a daemon per machine, and slow paths for big files |
| WebDAV | davfs2 needs root | Built in, slow, size limits, flaky | Yes | No, as you found |
| rclone mount on an HTTP/WebDAV endpoint | FUSE again | WinFsp again | Yes | No: same install problem, plus ours to serve |
| Windows Projected File System, NFS served from user space | | One OS each | Yes | No |
| Pointer files (DVC, git-annex, LFS) | | | | No: the workflow we were told is annoying |

Recommendation:
1. `Collection.export(directory, mode="symlink" | "copy" | "manifest")` and `qa collections export`. Layout: paths
   relative to the inputs' common folder (names stay unique, structure stays readable), sidecars linked next to
   their input, a `collection.json` with the ref, version and every item's source. `copy` is the answer for
   Windows without symlinks and for a laptop; `manifest` (a text file of local paths) for tools that take a list.
   Re-running updates the folder to a new version.
2. **Read-only can't come from a link.** It comes from where the data is: read-only mounts or permissions of the
   data folders. What QA-Board can do is *notice*: with size and mtime recorded, the collection's page and
   `export` say "3 inputs changed since version 2 was saved". That is honest and cheap; "prevent editing" through
   QA-Board is neither.
3. If a site wants a real read-only path for every shared collection, publish the tree from the server (a job on
   version save, an admin setting for the root). Don't build it before someone asks twice.

## Annotations: decide two things, build nothing yet
**Namespaces.** Annotations live in **annotation sets**, which work like collections and milestones already do,
so there is nothing new to learn or to authorize:
- a set belongs to a project (subprojects see it), has a name (`labels/faces-v2`) and a creator;
- **personal by default** (`shared` false: only its creator sees it), shared with the project by a developer;
- pinned for a group or for everyone, favorites: the same tables' pattern as `collection_pins`;
- an annotation is `(set, input, region?, label/data, author, time)`.

"Show the right annotations for me" is then: the viewer shows the sets you turned on, by default yours and the
project's pinned ones, and a link carries the choice. Per-user *and* per-project falls out of
personal/shared, without a second mechanism.

**Metadata is the same thing.** Today's input metadata is one global JSON per input, which is the wart: a project
overwrites it for the others. Don't patch it separately: metadata becomes the project's default annotation set
(whole-input, key/value), and what runs send goes there. One store, one filter engine, one permission model. This
is the main reason to settle the model before building either.

**Compete or integrate?** Integrate for making annotations, own showing and using them.
- Don't build a labeling tool. Polygons, brushes, keypoints, tracking, model-assisted labeling, review queues for
  labelers: CVAT, Label Studio and FiftyOne do this, and projects already have opinions.
- Do build: the store, the SDK (`annotations.add/list`, per set), **import/export** (COCO first, then what teams
  actually have), showing them in the image viewer (it already draws regions of interest), filtering inputs by
  them, and collections of regions.
- In the web UI, only what a *review* needs, because nobody opens CVAT for it: tags on an input, a box around "the
  problem is here", a note. `docs/evals-and-reviews-plan.md` needs these anyway; build them once, as annotations.

## Lineage
One table, when the first user needs it: `input_edges(child_input_id, parent_input_id, producer jsonb)` where
`producer` says what made the child (a run's id, or free-form `{tool, version, params}`), written by
`qaboard.inputs.add(..., derived_from=)`. The input's page lists "made from" and "used to make". No graph view, no
automatic invalidation, no recomputation: those belong to the pipeline. Outputs of QA-Board runs registered as
inputs get their edge for free (the producer is the run).

## Order of work
Each line is about one PR. 1-3 are foundation and safe to start now; 4-5 need an RFC first; 6-7 wait for a user.

1. **SDK parity**: `inputs.find`, `collections.create/save/list`, items with metadata and `local_path`, the `qa`
   commands; docs and skills.
2. **`qa inputs sync`** with `added_by`, `size`, `mtime` (one migration), and removing an input from a project.
3. **`qa collections export`** (link farm, copy, manifest), with "changed since" once 2 is in.
4. **RFC: annotation sets and per-project metadata** (the section above, made precise: schema, how runs' metadata
   moves, the filter SQL). Then metadata migrates; nothing visible changes except that the wart is gone.
5. **Regions**: annotations of kind region, collections of regions, `item.region` in runs, tags/box/note in the
   viewer. COCO import/export.
6. **Lineage edges**, with tuning sessions' lineage.
7. **Project inbox** (uploads) with quotas, if people without shared storage ask.

Explicitly not planned: holding or moving users' files outside an inbox, caches of derived data, a labeling editor,
virtual filesystems, stored-query collections, content-addressed storage.
