# Test on annotations: a QA-Board example

A toy detector and a toy denoiser, tested on what people marked on 3 photos ([docs](https://samsung.github.io/qaboard/docs/annotations-in-batches)).
The same `run()` serves 3 batches of `qa/batches.yaml`:

| `qa batch ...` | In the batch | Runs | Metrics |
|---|---|---|---|
| `photos` | only `inputs` | 3, one per photo | `found` |
| `street` | `annotations: {sets: labels/road-users}` | 3, one per photo | `missed`, `false_alarms` |
| `noise` | `annotations: {sets: noise/flat-areas}` and `one_run_per: annotation` | 4, one per flat area | `noise` of that area |

## Without a server
You need a `qa` newer than 2.2.0, numpy and pillow.

```bash
cd examples/annotations
pip install -U qaboard -r requirements.txt

# a photo and what's marked on it: the detector misses the person in gray, and finds two objects nobody marked
qa --offline --annotations '[{"labels": ["person"], "region": {"type": "bbox", "x": 470, "y": 170, "w": 36, "h": 110}}]' run --input street/crossing.jpg

# one region of the photo: the noise of the road
qa --offline --annotations '{"annotation": {"labels": ["road"], "region": {"type": "bbox", "x": 380, "y": 320, "w": 160, "h": 60}}}' run --input street/crossing.jpg
```

## With a server
Copy this folder in a git repository of yours, set `project.name` in *qaboard.yaml*, commit, and sign in with `qa auth login`. Then:

```bash
qa batch photos                 # a project exists once it has had a run

# in your project, people draw these in the web app
qa annotations import labels/road-users labels/road-users.json --images photos
qa annotations import noise/flat-areas labels/flat-areas.json --images photos

qa batch noise --list-inputs    # a line per run: crossing.jpg is there twice
qa batch street noise           # 3 runs, then 4
```

`qa` prints the address of the results. Then:
- **Move a region** in the web app, and run `qa batch street noise --action-on-existing skip`: only the runs it concerns start again.
- **Tune the denoiser** on the 4 areas: `qa --label strength batch noise --tuning-search '{"search_type": "grid", "parameter_search": {"strength": [1, 2, 3]}}'`

## Files
- `qa/main.py`: `run()`. `context.annotation` is the region a run is about, `context.annotations` all those of its photo.
- `labels/*.json`: the annotations, as COCO files.
- `make_photos.py` draws the photos and writes the labels: they're synthetic.
