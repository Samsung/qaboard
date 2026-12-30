# Plan: data management (inputs, collections, metadata, annotations, lineage)

Status: working notes, November 2026, for whoever works on this area, people and agents. It records what was
decided and why, what is deliberately left open, and the design problems we already know about, so that nobody
starts from zero. Decisions are marked **Decided**; the rest are directions to challenge.
What shipped first is in `docs/design/inputs-and-collections.md`; its known problems in `docs/todo/inputs.md`
("Inputs and collections").

## Words
- **Data** is the area: the sidebar's entry, the docs' section, this plan. Inputs, collections, and later
  annotations are pages of it.
- **Input** stays the unit: what a run runs on. `inputs:` in qaboard.yaml and batch files, `qa inputs`,
  `qaboard.inputs`, `/api/v1/inputs` and the tables keep their names: every project's files use them.
- **Collection**: a named, versioned list of inputs. Not "dataset": a collection is a list of references, and
  "dataset" suggests we hold the files.

## The boundary: a catalog, not a store, not a pipeline
QA-Board **knows about** data. It doesn't **hold** it and doesn't **make** it.

| | In QA-Board | Stays with the project / MLOps code |
|---|---|---|
| Files | Where they are (`database` + `path`), thumbnails | The bytes, their folders, moving and deleting them |
| Facts about an input, true whatever code runs on it | Metadata, tags, annotations, regions, who registered it | Reading proprietary formats (a plugin, or the project's `metadata()`) |
| Sets | Collections, their versions, who uses them | Sampling and balancing logic (a script, saved with the SDK) |
| Derived data | The **edge**: "input B was made from input A, by this code and these parameters" | Making B, caching it, invalidating the cache |

The test for a feature: **is it a fact about the data, or a function of code and parameters?** Facts go in the
catalog. Functions go in the pipeline, and their results come back as inputs with an edge to their sources. Two
cases that look alike:

- **A crop is a region, not a file.** `(input, region)` needs no new file, no cache and no pipeline: it is an
  annotation a collection member points to (`collection_members.region` is reserved for it), given to runs as
  `item.region`. It belongs here.
- **A post-processed image is a file that code made** (demosaiced, denoised, resized). It depends on code and
  parameters: the pipeline makes and caches it, then registers it. QA-Board records the edge and nothing more.
  Caching here would mean rebuilding DVC or Pachyderm, for preprocessing that differs in every project.

`docs/rfcs/dag-pipelines.md` (batches that depend on batches) is the same question for *outputs*; an output
registered as an input is where the two meet.

### What earlier attempts taught
Context that isn't in the code, from data-management efforts that came before this one:

- **Decided: QA-Board never receives users' input files. No upload, no inbox, no managed copy.** People organize
  their captures carefully, where they capture them, and they do update old files. A third place that the tool
  manages and they don't diverges from the originals, and nobody owns the difference. At least one earlier
  project failed on this. Registering paths in place has no such state to keep in sync.
- Consequence: **quotas on inputs can only count, never enforce.** We can show inputs and bytes per project and
  per person who registered them. The filesystem's quotas are the only real ones. Ownership (who registered what)
  is still worth recording.
- **Updating facts is fine, and expected.** Metadata changes: a corrected white balance, a new tag. The design
  below assumes it.
- Tools that make the folder the interface (pointer files, a `pull` before anything works) were reported as
  annoying. Tools where you iterate a list of paths from Python (FiftyOne) were reported as easy. We are on the
  second side: the list is the interface.

## The SDK (built with this plan)
The web app could do more than scripts could. Now:

```python
import qaboard
night = qaboard.inputs.find(only={"iso": ">=800"}, exclude={"location": "outdoor"}, folder="/mnt/data/night")
collection = qaboard.collections.create("night/hard-cases", night, notes="iso >= 800, not outdoor")
for item in qaboard.collections.get("night/hard-cases@1"):
    item.absolute_path   # for this platform: Windows paths through the site's path mappings
    item.metadata
collection.save([i for i in collection if i.metadata.get("sensor") == "imx-a"], notes="one sensor")   # version 2
qaboard.collections.list()
```

Sampling, balancing and deduplicating need no feature: they are Python between `find()` and `create()`.

**Decided: `find()` filters with `only` and `exclude`, the words and the matching of batch files** (`iso: '>=800'`,
lists, wildcards). People already know them, and a filter copied from a batch file gives the same inputs.
`search`, `folder` and `database` are for paths.

**Decided: filters run on the server, never in the client.** `GET /inputs` takes `only` and `exclude` and turns them
into SQL (`backend/inputs/collections.py` `match_sql`); an integration test checks on PostgreSQL that it keeps the
inputs batches' `match` keeps. What is left of two ways to filter:
- The web app's facets send `meta` (exact values to tick, ranges), in the same query. They can move to `only` when
  the facets count the way `only` matches (any case, wildcards). A `query` text syntax (`iso>=800 sensor:imx-a`)
  would then be one more front end; `query` was considered as the keyword and is kept for that.
- Batches filter on what the entrypoint's `metadata()` returns **now**; the server on what it **stored** from
  earlier runs and registrations. They agree when runs keep the server up to date.

Left for later: `qa collections create/save` and the same as `qa mcp` tools (shell scripts and agents use Python or
the HTTP API meanwhile).

## Metadata and annotations: the hard part
Nothing here is built. This section is the guidance to start from; expect an RFC before code.

### Today
An input has one JSON, `test_inputs.data.metadata`, shared by every project that uses the input. Runs **replace**
it with what their entrypoint's `metadata()` returns; `qaboard.inputs.add(metadata=)` and `qa inputs add` (what `metadata()` returns) **merge** into it. So the
last writer wins, across projects, with no record of who said what.

### An example of why one JSON isn't enough
One capture, `/mnt/captures/2026-11/night-street-0042.raw`, used by two projects, `isp/tuning` and `ml/detector`:

| Fact | Who knows it | Who should see it | Changes? |
|---|---|---|---|
| 4000×3000, 10 bits, Bayer RGGB, ISO 3200, 1/15 s, sensor `imx-a` | The file's header | Everyone | Only if the file does |
| As-shot white balance gains `[2.1, 1.0, 1.6]` | The camera | Everyone | No |
| Corrected white balance `[1.9, 1.0, 1.7]` | `isp/tuning`'s calibration | `isp/tuning`; others if they ask | Yes, when they recalibrate |
| Tags `night`, `street`, `flare` | Whoever looked at it | Everyone: they describe the scene | Yes, people add some |
| Tag `regression-2026-10` | `isp/tuning` | `isp/tuning` | Yes |
| 12 pedestrian boxes, 2 masks | `ml/detector`'s labelers, in CVAT | `ml/detector`; `isp/tuning` may want them for regions | Yes, labels get fixed |
| "Check the banding in the sky" | One engineer | That engineer, until shared | Yes |

Today all of it competes for the same keys. `white_balance` is the clear case: both values are right, for
different readers.

### Direction: sets, and views over them
- **Every fact is written to exactly one set.** A set has a scope and a name:
  - **base**: the site's facts about the file (first two rows). One per input, shared by all projects. Written by
    registration and by whatever extracts file metadata, not by runs.
  - **project sets**: a project's facts (`isp/tuning:calibration`, `ml/detector:labels/pedestrians-v2`). Each
    project has a default one, where its runs' `metadata()` goes.
  - **personal sets**: one person's, in a project. Shared when they choose.
  - **Annotations' sets** are shared like the inputs, seen from every project by default (`docs/design/annotations.md`).
- **Reads go through a view: an ordered list of sets.** The default view from project P for user U is: base, then
  P's ancestors' default sets, then P's, then U's personal ones that are turned on. This is what run code gets as
  `context.input_metadata` and `item.metadata`: flat, merged, so code doesn't care where a fact came from.
- **Writes never go through a view.** A write names its set. "Edit the merged value" is the source of every
  surprise in this kind of system.
- **Another project's facts are asked for by name**, like collections of another project
  (`isp/tuning:calibration`, readable with `project.read` on `isp/tuning`). No trick, no copy; the view can list it.
- **Scalars override, tags union.** For a key with one value, the later set of the view wins (the corrected white
  balance over the as-shot one), and the API can say which set each value came from. Tags are facts of their own,
  not a list under a `tags` key: a view shows the union. So "which tags does this image have?" is answered by the
  view, and "who said so?" by the set.
- **Shared tags** (`night`, `street`) are the open spot: they aren't facts of the file, and they aren't one
  project's. Two candidates: a site-wide curated set next to base that developers of any project using the input
  can write, or tags living in the project that added them with other projects' views including it. The first is
  simpler to explain and risks a mess of spellings; the second keeps ownership and needs views to be configured.
  Start with the first only if someone will curate the vocabulary.
- **Metadata and annotations are two stores** (decided in December 2026; this plan first had one). Metadata is a property
  of the input; annotations are what people and tools say on top of it, with labels, a region and an author
  (`docs/design/annotations.md`). The sets and views of this section are about metadata. If they are built, today's
  `data.metadata` becomes base plus each project's default set.

### Challenges we know about
1. **Splitting today's metadata**: which existing keys are base and which are a project's? Runs' `metadata()`
   mixes both. Probably: everything a run sends goes to its project's default set, and base is only filled by an
   explicit extractor. Then inputs shared by projects show different metadata per project until base exists.
2. **Who extracts file metadata, and when.** Deliberately untouched for now. Both the site (formats, sensors,
   conventions shared by all) and projects (their own sidecars) have a say; thumbnails already have site decoders
   (`qaboard.images` and `qaboard.thumbnails` entry points) and sidecar rules are per site. Open: is it a hook of the site package, of
   the project, or both; and does it run at registration, on a schedule, in capture scripts, or on demand? Don't
   build a sync or a scanner before one real workflow answers this.
3. **Reproducibility.** Collections are immutable versions; sets change. A run that read corrected white balance
   last month can't be replayed unless sets have history or snapshots. Cheapest first step: every fact keeps its
   author and time, and the run records the view it read. Snapshots (`labels/pedestrians@3`) when someone needs
   them, and then a collection version can pin one.
4. **Filters and facets over a view.** Today's facets parse one JSON per input. A view is several sets with
   precedence: either the SQL does it (a `DISTINCT ON` by key over the view's sets) or we keep an effective copy
   per project. Measure before choosing; `docs/todo/inputs.md` already has the facets' cost.
5. **Big annotations.** Masks and polygons for 50,000 images don't belong in PostgreSQL rows. Same answer as for
   inputs: the file a tool exported stays where it is, QA-Board records where, and indexes what filters and the
   viewer need (labels, counts, boxes).
6. **Deleting.** An upper set can't remove a base fact, only override it. If a base tag is wrong, fix base.
7. **Identity.** An input is its path. A moved file is a new input and loses its facts. A content fingerprint
   (size, mtime, optional hash) recorded at registration would let us notice and re-attach; it is the first thing
   to add when moves hurt.

## Annotation tools: host them, don't rebuild them
**Direction: QA-Board doesn't become a labeling tool.** Polygons, brushes, keypoints, tracking, model-assisted
labeling and labelers' queues exist in CVAT, Label Studio and FiftyOne. We are open to running them next to
QA-Board, on one condition: they load our data easily, and their results come back.

The workflow to aim for:
1. **From a collection, open it in the tool.** QA-Board creates the tool's task or dataset from a collection
   version. The tool reads the files where they are (same mounts: CVAT's share, Label Studio's local storage,
   FiftyOne's file paths). No copy. Each image carries our input id.
2. **People annotate there.**
3. **Results sync back** into a set named after the task (`ml/detector:cvat/pedestrians-v2`): pull the tool's
   export (COCO first), match by input id, replace the set's content. Idempotent, so it can run after every save or
   on a button.

Rules that keep it simple:
- **One direction.** The tool owns its annotations; QA-Board reads them. Seeding a task with existing boxes is a
  one-time export. Two-way sync means conflicts.
- **The tool is replaceable.** What we own is the set, its format on our side, and the import. A team that prefers
  another tool writes an importer, with the SDK.
- What the web app itself should let people add is only what a **review** needs, because nobody opens CVAT for
  it: a tag, a box around "the problem is here", a note. `docs/evals-and-reviews-plan.md` needs these too.

What works today, documented for users in `website/docs/data-lifecycle.mdx`: get the paths with
`qaboard.collections.get()`, load them in the tool, bring back simple facts as metadata. It is manual and metadata
is the single shared JSON, hence the section above.

## Collections as folders
**Decided for now: no virtual filesystem.** The list is the interface; a tool that wants a folder gets one made on
demand. Today that is a few lines of Python over `item.absolute_path` (symlinks, or copies on Windows where
symlinks need privileges), shown in the docs. A `qa collections export` is the next step if the recipe gets
copied around.

Why not more:
- A link gives no protection: a symlink or a hard link has the target's permissions. **Read-only comes from the
  data folders' permissions or mounts**, not from QA-Board. Hard links also only work inside one filesystem, and
  stop the owner from freeing space.
- FUSE (and rclone mounts) need an install per machine and don't work on most batch hosts and containers. WebDAV
  is slow and flaky on Windows and needs root on Linux.

If demand becomes real, the option that would feel native: **the server exports a read-only tree over NFS/SMB**,
mounted everywhere by IT like any share: `/qaboard/collections/<project>/<name>/@2/...`. It works on Linux and
Windows with nothing to install, and is truly read-only. Ideas for that day, not before: every shared collection
visible there without asking, and a `/qaboard/query/...` path that lists what a filter matches.

## Lineage
One table when the first user needs it: `input_edges(child_input_id, parent_input_id, producer jsonb)`, `producer`
being a run's id or `{tool, version, params}`, written by `qaboard.inputs.add(..., derived_from=)`. The input's
page lists "made from" and "used to make". No graph view, no invalidation, no recomputation: the pipeline's job.
Design it with tuning sessions' lineage (`docs/rfcs/enterprise-roadmap.md`, "Data management").

## Next
1. **RFC: sets and views** (the section above made precise: schema, how runs' metadata moves, the filter SQL,
   the default view). The decision that everything else waits for.
2. Then, in the order users ask: regions and `item.region`; tags, a box and a note in the viewer; the first hosted tool (COCO files are imported since: `qa annotations import`); lineage edges; `qa collections export`.
3. Small and independent: `qa collections create/save`, the web app's facets on `only`, who registered an input.

Not planned: receiving or moving users' files, caches of derived data, a labeling editor, virtual filesystems,
stored-query collections, two-way sync with annotation tools.
