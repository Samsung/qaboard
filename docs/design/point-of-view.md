# The commit page's glance

The page said "Regressed 8, largest: Overshoot +7.14 pts". It now also says what changed, in a sentence or two, and which run to
open first: "Edge overshoot (halos) got worse on both runs that measure it (up to +6.8 pts, past its target ≤ 5%). In
exchange, MTF50 (+52%) and Noise (-53%) improved."

## Decisions
- **Rules, no model** (`qaboard/point_of_view/`). `facts.py` finds what averages hide: runs that get worse together (a folder, a
  configuration, a word of their names), a metric whose median is fine and that gets much worse on some runs, runs that are gone,
  fewer tests. `rules.py` writes. Nothing is stored or sent. A version with an LLM was tried up to a scripted gateway, never
  with a real model, and removed: it is in the history of the branch `claude/point-of-view-poc`, commit 48c92cb.
- **In the browser, and in Python**: the page has all it takes, so it computes the sentence itself (`webapp/src/pointOfView/`): it
  follows filters without a request, and is there with the runs. `qa gate` asks the server for Python's
  (`GET /api/v1/commit/<sha>/point-of-view`). Twice the code, kept the same by the recorded cases: after a change,
  `tests/scripts/point_of_view/evaluate.py --write` saves Python's answers in `tests/fixtures/point-of-view.json`, and both test suites
  read them. Only exact ties round differently (85.625 → 85.62 or 85.63).
- **Fast**: a pass over the runs per metric, at most 50 metrics. 1000 runs and 12 metrics take 40 ms in the browser on a slow
  machine, less than matching them with their reference runs. No loop over runs inside another.
- **It describes, it doesn't judge**: no advice on what deserves people's time, no verdict on shipping (the gate's).
- **Short**: at most a few sentences, one run, 4 folded lines. The page has the runs, in order, and ways to go through them.
- **One box with the failed runs** when some failed: how many are new, then the rest. Else a box of its own.
- **Key metrics and tolerances are the project's** (`docs/rfcs/metrics.md`): `qaboard/key_metrics.py` says what matters, for the
  batch's own metrics file; `qaboard/tolerance.py` which changes are small. Without a tolerance: under 0.2%, 10% for times.
  A metric that crosses its target by less than that isn't told as past its target.
- **Silent when it can't say**: no key metrics (the owners', the code's or the metrics file's) or no values of them, runs that aren't finished, no reference, or
  results of two projects, or a batch compared with itself.
- **Like with like**: a run whose reference run is also another run's (a tuning's parameter sets, a configuration the reference
  doesn't have) isn't compared. When that's most runs, it's silent. When settings changed one for one (another model), it compares, and
  says what changed. Runs of the reference are only "gone" from a batch with the same label.
- **Nor two ground truths**: runs that didn't get the same annotations as their reference run, or whose area was redrawn, are left out, and it says how many. When they all are, that's all it says.
- **Better or worse, or both ways**: a metric improves when it's better on twice as many runs as it's worse on. When about as many get
  better and worse, about as much, it moved both ways: neither a regression nor something the average hides. When the average or most
  of those runs get worse, that's only for changes under 25%. One run that gets much worse among many that improve is said after
  the improvement.
- **"The reference", not its branch**: it can be a milestone or an old commit. The page has its name (a milestone's, the one people
  gave it), and the server says "the reference" of a commit.
- **With a filter, it's about the runs shown**: "Of the 12 runs shown: ...", and their averages are the Summary's. Of a single run,
  its card says as much. None of the reference's runs is "gone". A tuning filtered to one parameter set is compared like any batch.
- **Access**: the server reads the facts through its own API with the viewer's credentials (`backend/backend/caller_api.py`).

## Evaluation
`uv run tests/scripts/point_of_view/evaluate.py`, on `tests/scripts/point_of_view/cases/`: recorded from real runs of the stories in `examples/`
(`record_stories.py`, `record_cases.py`), or constructed (`construct_cases.py`). The right answers are in `expected.yaml`. The rules were
written while looking at most of them, so the score says little. On 5 cases they had never seen, they first named what matters
in 3, and said nothing false. Real commits, with what people said of them, are what's missing.

## Known limits
- Without a tolerance, times that move on few runs aren't told, or as varying from run to run: QA-Board doesn't measure noise.
  For the same reason "both ways" isn't a test of chance: it only compares how many runs moved, and how much.
- The server's calls to our own API count in the request limit and metrics of whoever runs `qa gate`.
