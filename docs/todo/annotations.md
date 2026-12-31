# To do: annotations, layers and collections of regions

What's left of this set of features, in one place to resume from. The sections: [README.md](README.md). Bugs and ideas about
inputs and collections in general are in [inputs.md](inputs.md).

**Start here**
- What it does: the user guide's *Work with your data* and *Annotations* (`website/docs/user-guide/`), and *Test on annotations* (`website/docs/annotations-in-batches.mdx`).
- Why it's like this: `docs/design/annotations.md`, `docs/design/annotations-user-stories.md`, `docs/rfcs/input-annotations.md` (sets, typed regions),
  `docs/design/export-to-collection.md`.
- Where it is: `backend/backend/inputs/annotations.py` and `annotation_catalog.py` (rules, SQL), `backend/backend/api/input_annotations.py`; `webapp/src/inputs/` (drawing, sets, collections),
  `webapp/src/viewers/images/runLayers.js` (what shows over runs' images), `webapp/src/image-viewer/layers.js` (how); `qaboard/matching.py` and `webapp/src/utils/runArea.js`
  (runs about a region).
- What shaped it: four people played by agents tried the whole flow in December 2026 (an algorithm engineer, a newcomer, a detector's developer, a data manager).
  At the end of the month, four more tried the editor (someone who labels fast, a keyboard and screen reader user, someone who marks sounds and videos, a newcomer).
  Looking at results was the strong part; keeping large sets in order was the weakest: since then, sets have a page, and labels are imported in one call. **Next, in this order**: results per
  label, who edits a shared set.

## To fix

### Results' pages
- **A batch on another project's collection only says `@3`**: no name, no link, nor that a newer version exists. A test set shared by several teams is the case that matters. [S, behaviour]
- **On a crowded image, pointing at a region gives its set and author, not its label**, which isn't drawn either. Say it first. And when a run's box and an annotation are at the same place, only the box's shows. [S, behaviour]
- **Two crops of a redrawn area are still compared pixel by pixel**: the viewer offers Difference and Wipe on two places of the input. Say "another area", and open side by side. [S, behaviour]
- **The strip of regions above an image** lists the layers one after the other: with four on, the last ones are out of sight. A chip per layer first, that hides or shows it. [M, behaviour]
- **Thumbnails don't say what an annotation is** (`webapp/src/viewers/media/ImageGrid.jsx`): no label nor description on hover, only the large image has them. [S, behaviour]
- **Boxes logged on the run's input** (`qaboard.Image(context.input_path, boxes=)`) only show in *Logged media*: compare its hash with `manifest.inputs.json`'s, which the viewer doesn't read. [S, behaviour]
- **"Region" or "area"**: the Inputs page and the docs say *region*, run cards and comparisons say *area* (*new area*, *redrawn area*: `matching/ReferenceMatchTag.jsx`, `comparison/sides.js`). Say *region* everywhere, in Python's messages too. [S, behaviour]
- **Links copied from the file browser or the Runs page** don't have the layers. [S, behaviour]
- **Trends and History don't say where the annotations changed between two commits**, so a step looks like the commit's. `metric_history` (`qa mcp`) does: the lists of commits answer a digest per batch with
  `?annotations=true` (`annotations_used`, `_annotations_used` in `models/Batch.py`). The pages have to ask for it, and mark the commits where `digest` changes and `tests` doesn't, like `other_annotations` in `evidence/answers.py`. [M, behaviour]
- **The Runs page's best values** don't say that some runs of an input were scored against other annotations. `find_runs` (`qa mcp`) does. [S, behaviour]
- **The commit page's filter** doesn't find runs by their region's labels, and Trends draw one line per input, whichever its region. [M, behaviour]

- **From a set of annotations to a test**: nothing leads from the drawing page to a batch that uses the set. The page of the sets gives the YAML to copy: a **Run tests on this set…** could fill the form. [M, behaviour]
- **The *Annotations changed* tag can't be clicked**: show what changed, and by whom (the audit log knows). [M, behaviour]
- **The commit page's filter** has no "scored against annotations" nor "annotations changed". [S, behaviour]
- **`--action-on-existing skip` on a new commit** reuses the previous attempt's local results without saying so. [S, behaviour]

### Inputs page and collections
- **An image replaced by one of another size** keeps its annotations, in the pixels of the one before: say it, and offer to scale them. [M, behaviour]
- **"Compare with flat" when it's already the reference** leads nowhere. [S, behaviour]
- **1 to 9 don't change the label of the box just drawn** once its label field closed: they choose the next one's. [S, behaviour]
- **Annotate this input** is offered for inputs that nobody can draw on (unreadable, or whose size isn't known). [S, behaviour]
- **Draw into…** doesn't remember a set across projects. [S, behaviour]
- **Set or collection?** Newcomers mix them up: a set has annotations, a collection has inputs or regions at a version. Say it where one makes either. [S, behaviour]
- **Versions of a collection** are only compared with the one just before, and an old one can't be made the latest again. A moved region counts as "+1 −1". [M, behaviour]
- **Words of undo**: "Deleted 5 regions" doesn't say that some were on another image. [S, behaviour]
- **Without a mouse, no box on a video**: *Add region* is only on images. The times (`I` `O`) and a box's fields work with the keyboard. [S, behaviour]
- **A phone's video whose size was recorded sideways** keeps it in `GET /inputs/<id>/annotations` until its thumbnail is made again or a box doesn't fit it (`size_for`), a box saved with it cannot be moved in the web app (which does not send the size, that the API takes), and goes in a collection only once it's moved. [S, behaviour]
- **A region can be made twice when a proxy gives up on a request the server is still working on** (504): the editor asks what's there before it sends it again, and it isn't there yet. A
  key made by the browser, unique on the server (a column of `annotations`), would settle it. Seen with a simulated server only. [S, API]
- **A region opened from a collection isn't outlined on the image**, only named in the title. [S, behaviour]

### Python and `qa`
- **Annotations about a whole input** (a photo's label): the server refuses them. When they come, `context.annotations`, collections (`{input, region: null, annotation}`) and the editor need them. [M, API]
- **Renaming a set in *batches.yaml* too** makes other runs than those with its old name (`input_annotations` has the names as written): the reference has to run again. Keeping the old name in YAML doesn't. [S, behaviour]
- **A project whose inputs are in its repository** (`database: data`), imported from another folder with absolute paths: they're other inputs than its runs', and `find()` gives both. [S, behaviour]
- **`previous_attempts`** don't say which annotations an attempt had. [S, API]
- **A new project can't start with its labels**: adding inputs or annotations needs a project that had a run. [S, behaviour]
- **`start_run(item)` doesn't say when the code never crops**, as `qa batch` does: code may crop from `item.region`, which it can't see. [S, behaviour]
- **`qa --json batch` and `qa mcp` don't say which runs never read their region** (`region_not_read`): an agent sees "passed". [S, API]
- **`start_run(input="/abs/path")` and `qa batch /abs/path` register the input under `/`**, unlike `qaboard.inputs.add()`. The database is part of a run's identity: warn first. [S, behaviour]

## To decide

### Keeping sets in order
- **Who edits a shared set**: only its creator, or everyone who sees it. A team in between (members of a project, a group)? [M, behaviour]
- **Giving a set to someone**, e.g. when its creator leaves: only server admins can change it then. [S, behaviour]
- **Merging sets, renaming a label in a whole set, moving a region to another set** (now: copy, then delete), from the page of the sets. [M, behaviour]
- **A set's list of labels**: anyone types what they want, and `truk` next to `truck`. [M, behaviour]
- **Which set is the project's ground truth**: Layers shows all sets as equals. [M, behaviour]
- **Set names are like paths, but nobody owns a prefix**, and they're first come, first served on the whole server: anyone can take `labels/cars`, or make `alice/annotations` before alice does (hers is then `alice/annotations-2`). [S, behaviour]
- **Someone who can open an input but not a project** can learn the names of its sets, their authors, and the project's when a run used a set restricted to it (`data.annotations`). Accepted for
  on-premise servers, whose people read the same storage. For servers where they don't: hide them like `made_from` hides runs (`backend/inputs/lineage.py`), or share by namespace like
  `inputs.shared_by`. [S, behaviour]

### From results to marking
- **Drawing on the results' pages.** Today a link opens the input's page (*Annotate this input*), on purpose: ask people who review results first. Look too at the tools that teams already have: some
  built theirs on the Annotorious library, and stay on its version 2. Reading and writing their annotations may be better than a second editor. The server already reads other apps' annotations
  (`backend/backend/annotations.py`). [L, behaviour]
- **Telling a set's author that a region is wrong**, when one can't edit it: a comment, or a suggestion. [M, behaviour]

### Tests on regions
- **Results per label**: how a run on a whole image reports a number per region or per label, and a gate rule about one label ("no more cyclists missed"). [L, API]
- **How to run the reference again when annotations changed**: the pages and the gate ask for it, and leave the runs out until then. A button next to *Annotations changed*, or the server does it by itself? [M, behaviour]
- **After a region is redrawn, the old run stays in its batch**, and counts. The server can't tell that it isn't wanted (a collection can have both), and has no state for a run that's kept but not
  counted. `qa batch` says which runs are about annotations that are gone (not for collections): should it take them out? [M, behaviour]
- **Boxes logged from memory** don't show on the run's saved output, whose bytes differ. `qaboard.Image(..., of="output.png")` could say which file they're about: never a guess. [S, API]
- **Logging images with boxes from `qa run`** means writing `media.jsonl`: `context.log()`, like `start_run()`'s? [M, API]
- **Matching detections with the ground truth** (found, missed, false alarms). Today, the code says it by logging its boxes in groups. [L, behaviour]
- **Saving exports as a collection, without a Unix account on the server**: refused, as copies are made as the person (`check_can_copy` in `backend/backend/api/export_files.py`). For runs that sent
  their files, the server could copy them itself. [M, behaviour]

### More kinds of annotations
- **Masks, polygons**: every region has a `type`, and batches stop on those they don't know. Snapping to a rule (a color filter's pattern) too. [L, behaviour]
- **"Checked, nothing here"**: an image without regions looks the same whether nobody looked or nothing was found. Roboflow (*Mark null*) and labelImg (*verified*) have a key for it. It
  would be an annotation about the whole input, in a set. [M, behaviour]
- **A box that moves with what it's on**, in a video: another region is needed each time. Positions at a few times, and lines between them (CVAT's tracks)? It's the start of a labeling tool. [L, behaviour]

## To check
- **Annotations given to runs on LSF, Kubernetes and Windows** (`as_option` in `qaboard/run_annotations.py`: a file, or compressed): tried with the local runner only.
- **"Made from"**, for files exported as a collection, on a server that knows people's Unix accounts: none of the testers could try it.
- **A real touch screen, Firefox, Safari, a screen reader**: only tried in Chromium, and with a phone emulated.
- **100,000 annotated inputs**: the counts by set and label were measured with 50,000 annotations (125 ms).
- **The score's slider with hundreds of viewers on the page**: each step draws them all again.
- **The warning about regions never read, with remote runners** (LSF, Kubernetes): tried with the local one.
- **Very old databases**: opening an input by its path uses the index `ix_test_inputs_path`, that the models create and no migration does.

## Known limits
- **Imports read COCO's boxes only**, not its masks nor keypoints, and no other format (YOLO, Pascal VOC, CVAT's XML): `qaboard.annotations.save()` takes what a few lines of Python read.
- **Batches with `one_run_per: annotation` that the server lists with the project's code** (*Available Tests*, when the code computes the batches) show a run per input, with a warning: that code has no token to read
  the annotations. The batch itself is right.
- **Comparisons count the annotations that changed only up to 100 per run**: beyond, they say that they differ.
- **More than about 120 KB of annotations, once compressed, for one run on a runner that shares no folder** (Kubernetes with uploads): `qa batch` refuses, and says to choose fewer.
- **The warning that `run()` never read its region stays silent when unsure**, e.g. for code that passes all its parameters on (`qaboard/region_use.py`). A false alarm would be worse.
- **There are ten automatic colors for sets**, one per set everywhere: two sets of an image can have the same, choose one's. Labels are written for up to 60 regions on an image.
- **What was copied by a run or a collection doesn't follow the annotation**: a collection says what changed since, and updates in one click.
- **Regions saved in collections before December 2026** only say if they moved or were deleted.
- **With a date, who sees a set is as now**: a pattern leaves out one made personal since. When it was archived is only known for the last time. An import that was still saving at that time can count or not. Sets renamed before September 2027 only know their name of then.
- **The list of sets of a project** has those that everyone sees only once they have a region on one of its inputs. To draw in someone else's before, type its name in **New set…**.
- **Nobody draws on a folder's pictures** (which file would a region be on?), nor on the preview of an input whose size the server doesn't know, e.g. from a site's decoder that doesn't say
  `image.info['qaboard_size']`.
- **Annotations of a deleted input go with it**. Regions of a collection keep the input, and the public id of an annotation that may be gone.
- **Undo and redo are for the input shown**, and forgotten when the viewer closes. Ticked regions are forgotten when the page is reloaded.
