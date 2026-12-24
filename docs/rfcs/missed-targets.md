# RFC: say that a run misses its targets

Status: accepted, implemented.

## Why
A run can go wrong in two ways, and people want to say both:

- **It didn't work**: it crashed, or its output is unusable. That's `is_failed`.
- **It worked, and the result isn't good enough**: PSNR under 30 dB, 3 tests failed, no face found.

QA-Board only has a word for the first. So a commit whose tests fail has a green ✓ in the lists and in its header,
and projects that want red return `is_failed: True`, which does more than change a color:

- Failed runs are **left out of the commit's averages** (`backend/backend/metrics_aggregation.py`). Marking the run
  with the worst PSNR as failed makes the average PSNR better.
- `qa` doesn't call `postprocess()` after a failed `run()`, `qa run` exits with an error, and the card says **Failed:
  see the logs**, where there is nothing to see.
- Nobody can tell a crash from a bad result anymore.

## Proposal
Two independent facts about a run: its **status** (running, finished, failed), as today, and whether it **misses its
targets**. The words in the web app are "Failed" and "Misses its targets".

### 1. For a threshold: `target_passfail`, which exists
```yaml title="qa/metrics.yaml"
available_metrics:
  psnr:
    smaller_is_better: false
    target: 30
    target_passfail: true     # a run under 30 dB misses its targets
  runtime:
    smaller_is_better: true
    target: 40                # a goal: colors, but no verdict
```
```python
return {"failed": Metric(3, smaller_is_better=True, target=0, target_passfail=True)}
```
`metrics.yaml`, `define_metric()` and `Metric()` accept it today; it only makes the tables' cells green or red. We
give it its meaning everywhere else. There is nothing new to learn, and projects that already use it get the new
state without a change.

A plain `target` stays a goal: many projects set aspirational ones that no run meets, and a page where every run is
marked says nothing.

### 2. For anything else: `missed`, with the reason
Some conditions aren't a threshold on one metric, or depend on the input:
```python
def run(context):
  faces = detect(context.input_path)
  metrics = {"faces": len(faces)}
  if not faces:
    metrics["missed"] = "no face found"        # or a list of reasons
  return metrics
```
```python
with qaboard.start_run(input="portrait/01.jpg") as run:
  run.log({"faces": 0})
  run.missed("no face found")
```
A reason is required, and it's what the web app shows: "Misses its targets: no face found". A boolean would bring back
the question "why?".

### What doesn't change
- `is_failed` means what it means today. Projects that return it for bad results keep their red, and the docs say
  what to use instead.
- Runs that miss their targets count in the averages, and `postprocess()` is called.
- `qa run` and `qa batch` exit with 0. Whether a change can ship is the [gate](../../website/docs/quality-gate.mdx)'s
  decision, in one place.

## Where it shows
| Where | Today | With this |
|---|---|---|
| Lists of commits, the commit's header, home | ✓ 13/13 | **3 miss their targets**, in amber; red stays for failed runs |
| Order of the runs | those that *newly* miss a target come first among **Regressed** | a section **Miss their targets** after **Failed**, those that also miss them in the reference last |
| Run card | the metric is red | the reason: "PSNR 28.1 dB, target ≥ 30 dB" |
| Filters | `status:failed` | also `status:missed` |
| `qa gate` | `max_failed_runs` | also `max_missed_runs`: none by default, so that no gate starts failing |
| Notifications, `qa mcp` | failed runs | both counts |
| `qa runs`, `qa batch` | ok, or failed | a status `missed` and why; `qa batch` ends with the runs that miss their targets, and says so in the commit's status on the git host, which stays green |
| Python and JSON | `state`, `is_failed` | `Run.status`, one word: `missed` too. `missed` in `qa batch --json` |
| Runs page, Logs, Activity, an input's runs, folders, milestones | done, or failed | an amber mark with the reason, and a filter where there is one for failed runs |

## How
**Computed when results arrive, stored with the run** (`outputs.missed: [{metric, value, target, smaller_is_better} |
{reason}]`, NULL without any). It's a column rather than a key of `data`: counting doesn't read the runs' JSON. The lists
of commits count the runs of hundreds of batches in one query (`Batch.py`), which can't read each commit's metrics
file. It also keeps history honest: raising a target tomorrow doesn't turn last month's commits amber.

The cost: older runs have no `missed`. Pages show them as today. Whether a miss is new is read from the
reference run's metrics, so it works with older references. No backfill.

In steps, each useful alone:
1. `target_passfail`, and `missed` from `run()` and the SDK: computed on the server, counted per batch, in the API.
2. Shown in lists, header, home, order and cards.
3. `max_missed_runs` in the gate, `status:missed`, notifications.
4. Everywhere else people and scripts read how a run went: `qa`, `Run`, the API's lists, the Runs page.

Left as they are, because they're about crashes, not results: what `qa redo`, retries and "do the failed runs again" pick,
the servers' monitoring, storage, the audit log, and what counts as "Needs attention" on the home page.

The rules are in `qaboard/targets.py`, for `qa` (which says it in the terminal) and the server
(`backend/backend/missed.py`). Test reports give `failed` and `errors` pass/fail targets of 0. A `missed` that is a number
stays a metric.

## Not chosen
- **`is_failed: "a reason"`**, or a third value of it: old servers and scripts read any string as true, a crash.
- **A verdict from the gate's rules** (`gate.rules`): they're about a commit against its reference. A run's own targets
  are true without a reference, and shown before any CI job runs the gate.
- **Every `target` counts**: see above. It would also change what existing projects see, without asking them.
- **`passed: true/false`**: a missing `passed` would be ambiguous, and the most common mistake would be silent.

## Decided
1. The key is `missed`: `missed_targets` is longer and clearer, but "no face found" isn't a target.
2. Missed targets are amber in the lists: red keeps meaning "it didn't work, look at the logs".
3. `qa run` and `qa batch` exit with 0. The gate decides what can ship.
4. **The gate** says how many runs miss their targets even without `max_missed_runs`, and passes: people see it before
   they decide on a limit. With a limit:
   - It's the stricter of the commit's and the project's, like `max_failed_runs`. A failing check lists the runs and why.
   - A server that doesn't send `missed` makes the check unknown, so the gate can't decide: passing would be a lie.
     Runs from before their server saved `missed` count as missing nothing: they can't be told from those that don't.
   - Project settings have `max_missed_runs` only when it's set: older versions of `qa` fail on a key they don't know, and
     ask for an upgrade.
5. **A run that failed is only failed**, whatever it misses: in counts, filters, emails and `qa mcp`.
6. `status:missed` is written after `status:success` in the text filters search: these runs worked, so `status:success`
   keeps the same runs as before. `/api/v1/runs?status=missed` is the same, and `finished` still has them.
7. **Emails** say both counts and list why runs miss their targets. Who gets one, and when, doesn't change, nor
   does the `X-QABoard-Status` header, that people's mail rules read.
8. **`qa mcp`** says whether a miss is new, like the web app: it isn't when the reference run misses the same metrics'
   targets, and gave the same reasons. When the reference has no `missed`, its values are checked against the targets.
