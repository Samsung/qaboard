# Smart search of inputs, and what comes after it

Status: release 1 built (December 2026): text and "find similar" search on the Inputs page, with a CLIP-like model
in a service of its own. The rest of this page is directions, not decisions.

## What's built
- **A model service** (`services/embeddings/`, compose profile `embeddings`): OpenCLIP, any model by name
  (`QABOARD_CLIP_MODEL`), CPU or GPU, downloaded on first start. Three JSON calls (`/info`, `/embed/images`,
  `/embed/texts`): sites can put any model behind them. `toy/colors` needs no weights, for dev and tests.
  Why a service and not a backend dependency: PyTorch and the weights would add ~2 GB to the backend's image and
  ~0.5-2 GB of memory to every uWSGI process; one container serves all of them, can sit on a GPU machine, and can be
  replaced without touching QA-Board. Immich made the same split for the same reasons.
- **Background indexing** (`backend/jobs/index_inputs.py`, a job of the jobs worker, scheduled every 15 min when
  `QABOARD_EMBEDDINGS_URL` is set): the newest inputs without an embedding for the current model first; their grid
  thumbnail (made and kept when missing: indexing also warms the thumbnails), else a preview runs sent; at most
  `per_minute` images, for at most `minutes` per run, so it never competes with people for decodes (it waits, then
  gives up, when people's thumbnails take the slots). Inputs without an image get a row with `error`, retried weekly.
- **Storage**: `input_embeddings (test_input_id, model, embedding bytea float16, source, error, computed_at)`. A new
  model is new rows: switching models re-indexes without losing the old vectors until someone deletes them.
- **Search** (`GET /api/v1/inputs?ask=` / `similar=`, `backend/embeddings.py`): the filters (folder, metadata,
  path search, live...) select candidates in SQL as usual, then they're ranked by cosine similarity in the process
  that answers, with their vectors read from the database, or for big projects from a matrix it keeps (int8 codes with
  a scale per row), refreshed incrementally (`computed_at`). The page's count is the number ranked;
  the metadata facets stay those of every match.
- **Web app**: a **Smart** toggle in the Inputs search box (`?ask=`), **Find similar** in the viewer (`?similar=`),
  "N matches not indexed yet".

### Why no pgvector
It would be the natural choice, but it's an extension: the compose image (`postgres:*-alpine`) doesn't have it, and
sites with a managed or IT-run PostgreSQL often can't install it (SIRC and DSK run PostgreSQL 12: pgvector 0.8 dropped
it, 0.7.x is the last). Brute force in numpy is enough at QA-Board's sizes: a project's inputs (typically up to ~30k),
already narrowed by filters. Where the vectors come from depends on how many inputs the filters keep (`embeddings.rank`):
- up to 5,000 (`DIRECT_MAX`): read from the database for each search, ~15 ms for 1,000, ~40 ms for 5,000 (512
  dimensions). Nothing to load or keep in memory;
- more: from a matrix of every input's vectors in each process (int8 codes; scores within ~0.002 of float32's), ~20 ms
  for 30k candidates whether it holds 30k or 1M vectors. ~550 bytes per input at 512 dimensions: 55 MB per uWSGI
  process for 100k inputs, 540 MB for 1M. It's loaded in the background (~4 s for 200k, ~8 s for 1M), and until it's
  there the vectors are read from the database: ~0.25 s for 20k, ~0.5 s for 50k. Above 50k, the search waits for it.

Every search used the matrix at first. uWSGI replaces its processes every hour, so the first searches in each one loaded
the whole server's vectors, twice (the page and its counts are two requests), for projects of 1,000 inputs.

The candidates' query (the same as "Select all matching") comes first, in SQL. The page's counts (`facets=folders`) only
count the candidates with an embedding: they don't embed the text nor rank.

The model is the other cost: a text takes 50-80 ms on 4 CPU cores. The service embeds one batch of images at a time, and
texts don't wait for it: they did, and a batch of 16 images takes 0.7 s with ViT-B-32, 9 s with ViT-L-14.

What pgvector would bring: no memory per process, filters, ranking and paging in one SQL query (`ORDER BY
embedding <=> :q LIMIT 50`), and HNSW indexes for millions of rows. At ~30k per project, latency would barely change
(HNSW with filters is approximate and needs care: `hnsw.iterative_scan` in 0.8). The step when it's needed: the table
already has the right shape (`ALTER COLUMN embedding TYPE vector(512)` or `halfvec`), or one shared index in the
embeddings service.

### How a text is ranked
A search is given to the model as a caption, `a photo of {search}.` (as typed when it already names a kind of image:
*a blurry photo of...*, *screenshots...*), and the images are ranked by their dot product with that caption's vector minus 0.8 of its projection on
`a blank, empty image.`'s (`embeddings.embed_text`): as much as the search is close to blank images in the model
(0.68 for *tree*, 0.46 for *a cyclist in the rain* with CLIP), nothing where they're unrelated. Typed as they are, searches ranked near-white
images (masks, icons, flat or tiny images) above what they asked for: CLIP was trained on captions, and blank images
are close to every short text. Scores are no longer cosine similarities, which nothing shows.

Measured with the default model (ViT-B-32/laion2b) on CIFAR-100's test set (20 per class, 100 classes, 5 of them trees)
and 400 near-white images of 64-256 px, each through the grid's thumbnail (transparency on white), 10 one-word
searches, their top 20:

| ranking | right subject | near-white | first near-white |
|---|---|---|---|
| as typed (before) | 137/200 | 36 | 1st to 80th |
| `a photo of a {}.` | 156/200 | 0 | 21st to 293rd |
| `a photo of a {}.` minus `a photo.` | 149/200 | 28 | |
| `a photo of {}.` minus 0.5 × `a blank white image.` | 166/200 | 0 | 184th to 1,137th |
| `a photo of {}.` minus 0.5 × `a blank, empty image.` | 173/200 | 0 | 106th to 652nd |
| `a photo of {}.` minus 0.8 × its projection on `a blank, empty image.` (now) | 171/200 | 0 | 126th to 816th |

Subtracting a neutral caption ranks what looks like a photo lower, so blank images come back up; a weight of 1 on the
blank caption starts to cost right subjects (155/200). A fixed share of the blank
caption's vector ranked by "not blank" in models whose texts aren't all alike, like `toy/colors` (the end-to-end
tests'): the projection leaves their searches as they are. That model now reads words without their punctuation. Plural captions (*trees*) did worse than singular ones on this
data: what people type is kept. Photos of real inputs would tell more: CIFAR's images are 32 px.

### Known limits
- An input whose file changes keeps its old embedding: rare for datasets. `file_mtime` keeps the file's modification
  time when it was embedded (null for previews), so a later version can index changed files again; until then,
  `DELETE FROM input_embeddings WHERE test_input_id = ...` re-indexes one.
- Ranking isn't filtering: there is no threshold, every indexed match is listed. CLIP's scores aren't calibrated
  across queries (0.25 can be a great match for one text and noise for another), so a fixed cut-off would mislead.
  A relative cut (scores far below the top) could come later if people ask.
- The 500k most recent candidates are ranked (`MAX_SMART_CANDIDATES`); `smart.capped` says when more matched.
- Thumbnails of raw data are tone-mapped by site decoders: the model sees what they make, which may be far from the
  photos it was trained on. Worth checking per site before announcing the feature.

## Is it generic enough?
Yes for the mechanism, not for the model. The model is a choice per site (or per project, later): CLIP-like models
work on scenes; medical, industrial, depth or thermal data need a domain model, and some teams will want a
model they trained. The service protocol is the extension point: any model that maps images (and optionally text)
into one space fits. "Find similar" needs only an image model: a site with a self-supervised domain model (DINOv2,
their own) can answer `/embed/texts` with 501 and still get similarity search.

## Directions, by value for QA teams
What people do on the Inputs page is build test sets: "the hard cases", "night scenes with pedestrians", "everything
like this failure". The ordering below is by how much it helps that, and how much it reuses what exists.

1. **"Like these failures"**: find similar from *several* inputs (the mean of their vectors), started from a
   commit's failed or regressed runs. The most direct use for QA: a regression on 5 images becomes a collection of
   the 200 inputs most like them, to check the fix on. Cheap: the API takes a list, the commit page links to it.
2. **Near-duplicates and coverage**: pairs above a high similarity (bursts, the same scene captured twice) inflate
   collections and averages; clusters show what a dataset has a lot of and what it lacks. This is Voxel51's
   "uniqueness" and "representativeness" (FiftyOne Brain), and it's what makes small, diverse regression sets. A
   job computes clusters per project; the Inputs page gets a "cluster" facet and a "dedupe this selection" action.
3. **Auto-tags as metadata** (zero-shot): admins or project owners list labels (`night, rain, tunnel, backlit,
   indoor`), the job writes the best ones into the inputs' metadata, and the existing metadata facets, collections'
   `only:` rules and `qaboard.inputs.find()` filter on them with no new UI. CLIP's zero-shot labels are noisy: write
   them under a prefix (`auto.scene`) with their score, never over metadata people sent.
4. **An embedding map**: a 2D projection (UMAP) of a project's inputs, colored by a metadata key or by a metric of a
   batch, to select regions with a lasso. Impressive and occasionally decisive (a whole cluster that regressed), but
   the most UI work; after 1-3.
5. **Detection / segmentation as metadata**: running a detector (YOLO-class, or open-vocabulary like Grounding DINO /
   OWL-ViT) to store objects per input (`person: 3, car: 1`, boxes as annotations). Useful ("at least 2 pedestrians,
   at night"), but it's a different kind of work: heavier models, per-domain choices, versioned outputs that people
   will want to correct. QA-Board already has the pieces to receive it: runs and `qa inputs add` send metadata, and
   annotation sources show boxes (`backend/annotations.py`). Better as "bring your own enrichment" (a batch that
   runs the team's detector and sends metadata) than as models QA-Board runs.
6. **Image-quality metrics as metadata**: no-reference IQA (sharpness, noise estimates, exposure, MUSIQ-like
   scores) is probably more useful to image-quality teams than semantics: "the blurriest inputs", "underexposed".
   Same delivery as 5: a job or a batch that writes metadata.
7. **Outputs, not only inputs**: embeddings of runs' output images find "outputs that look different from the
   reference's" across a batch, a semantic diff. Later, once inputs prove the value.

What QA-Board should not try to become: a labeling tool or a dataset version manager. FiftyOne, CVAT and Label Studio
do that; QA-Board's edge is that every input is tied to the runs, metrics and commits that used it.
