# Stand-ins
Pictures shown in the docs until a planned shot is captured from the demo stack: see "Stand-ins" in
[`../README.md`](../README.md). A shot's `standin:` key in `../shots.yaml` names its files here.

`make.py` makes those of the recording viewer (`commit/recording`) and of the list of events (`commit/events`): run it again when
a viewer changes, then update
the size and the numbers of `alt` and `caption` in `../shots.yaml`.

`pipelines.py` makes the pipelines' (`commit/pipeline`, `commit/pipeline-step`, `commit/pipeline-running`,
`commit/pipeline-failed`): it runs the camera ISP example on its charts, then takes pictures of the web app's production
build with the API mocked (`webapp/e2e/standins/pipelines.standin.js`, run with `STANDINS=1`). After `npm run build` in
`webapp/`: `uv run docs-media/standins/pipelines.py`.

Those of the annotations (`inputs/annotate`, `inputs/annotated-inputs`, `inputs/collection-of-regions`, `commit/image-layers`,
`commit/image-layers-menu`, `commit/region-runs`, `commit/export-collection`) are the captures of their own spec, `shots/annotations.spec.ts`,
on a development server (`tests/scripts/dev.py`, with the web app's production build and Cantaloupe) with the data of
`demo/annotated_photos.py`: the same as on the demo stack, but the dates.

When a shot is published, delete its files and its `standin:` key in the same pull request. Keep this folder, even
empty: the docs image copies it (`website/Dockerfile`).
