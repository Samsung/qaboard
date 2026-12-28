# Design: from a robot's log to an answer

**Goal.** `qa upload log.mcap` gives a list of what went wrong and when, compared with the reference, next to the two
recordings. Three lines of qaboard.yaml add plots and metrics of the topics you name.

Written in December 2026. A (`qa` reads recordings, in `qaboard/recordings.py`, but for `qa recordings read`), B (the list of events) and C (one time for the card) are built. It comes from a study of Rerun, Foxglove and SignalFlag.
**Checked** means read in the code or tried. The experiments used small made-up files on a machine without a GPU.

## What a person sees
```
Events                               2 new · 1 gone · 6 in both                 [ ] Warnings (41)
  00:12.4   ERROR   collision        with pallet_3                     new
  00:31.0   ERROR   planner          no path found (x14, 3.2 s)        new
  00:40.2   ERROR   lidar            timeout (1.0 s)                   gone
  Show the 6 in both
Recording     [ new, at 00:12.4 ]  [ reference, at 00:12.4 ]
Topics        speed ───╱╲──│────   cross-track error ──╱──│───         │ = 00:12.4
```
- New and gone come first, by time, with the errors that changed: a collision with a person isn't the reference's with a pallet. What is in both is
  folded, and its errors are counted in the header: "nothing new" alone would say that all is well. Warnings are counted and hidden, behind the only control.
- A click moves both recordings and the topics' plots. The time goes in the page's link.
- As built, an icon says the severity instead of a word, what is gone is struck through, and an event that repeats more than three times
  is one line that opens. A click marks the event. With a recording on the card, a second click goes back there, instead of forgetting the
  event: people play from an event, then want to see it again. Logs have several events at the same time ("goal failed", and a warning that says it's
  aborting): the link marks the most serious.
- "No errors in the log" shows only when the recording has log messages or diagnostics. Without them, nothing is said and no metric is sent: a count
  of 0 would claim something nobody measured. Same for a reference without events: nothing is "new" then.

## Piece 1. Events: the file
One JSON object per line, in `events.jsonl` or `<name>.events.jsonl`. Projects may have a file of that name for something else: a file
whose lines have no numeric `time` and no `name` isn't one of ours, and opens as text.
```json
{"time": 12.4, "name": "collision", "severity": "error", "text": "with pallet_3"}
{"time": 31.0, "duration": 3.2, "count": 14, "name": "planner", "severity": "error", "text": "no path found"}
```
- `time`: seconds since the start of the recording. `name` is required too. `severity`: `info` (default), `warning`, `error`.
- Readers skip fields and lines they don't know, like `series.jsonl`. People can write this file from any language.

**Read from an MCAP without configuration** (checked with a prototype, on a file with each of these):

| In the MCAP | Becomes |
|---|---|
| Log messages: `rcl_interfaces/Log`, `rosgraph_msgs/Log`, `foxglove.Log`, at warning or above | `name`: the node. Fatal and critical are `error` |
| `diagnostic_msgs/DiagnosticArray` | One event from the first bad status to the next change, with its duration |
| `foxglove.Event` | `name`, `severity` and `text` from its metadata, else the first pair as the name |

The same message repeated within 5 seconds is one event with a `count` (on real logs, what is throttled to once a second comes back a bit
later than that). Numbers in the text are ignored to compare it.
A file keeps 1,000 events, errors first; the metrics count all of them.

A `.rrd` isn't read: Python needs `rerun-sdk` for it, a download of 160 MB or more. Its users write the file above.

**New, gone or changed.** Per name and severity, pair the events with the same text (numbers aside), then the others, the closest in time
first; what is left on a side is new or gone. A pair of errors with different texts is "changed", also when only one has a text. No
threshold to tune: a pair a second or more apart shows "was at 00:19.1", once what is in both is unfolded.

**Metrics.** `events/errors` and `events/warnings`, zeros included, when the recording has log messages, diagnostics or events. Also `events/<name>` for names listed in
qaboard.yaml, zeros included. `Metric(n, aggregation="sum", smaller_is_better=True)` is enough (checked). In the gate:
```yaml
rules:
  - {metric: events/collision, max: 0, aggregate: max}
```
`aggregate: max` matters. Checked with `check_rule`: with the default, the median, one run in three with a collision
passes, with a note. A metric that is missing fails the rule, which is why we send zeros.

## Piece 2. Topics: series and metrics
```yaml
outputs:
  recordings:
    events: [collision, disengagement]        # always counted, even when there are none
    topics:
      speed: /odom.twist.twist.linear.x        # a plot
      cross-track error:                       # a plot and three metrics
        topic: /control/debug.cross_track_error
        metrics: [max, p95, {time_over: 0.5}]
```
- Gives `<name>.series.json` for the series viewer (checked: `SeriesWriter` can start its clock with the recording), and `cross-track error/max`, `/p95`, `/time over 0.5` (seconds).
  Units and directions stay in the metrics file, as for any metric.
- A path is a topic, its fields, and `[0]`. No arithmetic, filters or units. For more, the SDK, same function:
```python
rec = qaboard.read_recording("log.mcap", topics={"speed": "/odom.twist.twist.linear.x"})
rec.events, rec.metrics                     # to return from run()
times, values = rec.values("speed")          # for your own computation
```
- **Where**: in `qa`, on the machine that has the file. The server never decodes logs. It runs in `qa upload`, and at the
  end of `qa run` when `outputs.recordings` is there. So a project gets it without code changes.
- `abs: true` takes the metrics of the absolute values: errors to a path have a sign, and `max` would only see one side.
- **Cost** (checked): 1 GB of messages, 0.5 GB on disk, read in under a second with 30 MB of memory. Cached disk and
  repeated data: expect slower on real logs. `--no-read` turns it off.
- **Install**: `pip install "qaboard[recordings]"`: `mcap`, `mcap-protobuf-support` (MIT), and
  `rosbags` (Apache 2.0), that also decodes ROS 1 and ROS 2 messages. About 40 MB installed, on top of the numpy that `qa` already brings. Without it, `qa upload`
  still sends the file, and prints that command.

**`.bag` and `.db3`**: converted by `rosbags` when the extra is there, and the MCAP is what we save (both conversions
checked; the one from `.bag` opened in the viewer). Old `.db3` files don't hold their message types: the topics with custom types are
left out, and `qa` names them. What happens to the original:
- `qa upload` doesn't send it, unless topics were left out: then the run has both files.
- `qa run` never deletes or moves it: it can be a link to the input, or a file that the project's code reads later. When the run's files
  are sent to the server, it isn't sent, nor in the manifest (`qaboard/left_out.py`), unless topics were left out or `outputs.live` lists it.
  In a storage shared with the server, the run has both files. The run's log says which it is.

**Runs already on the server**: `qa recordings read <url>` downloads each run's file, computes, and adds the metrics
(`run.log_metrics`, checked: it works over HTTP, and says who added them). It can't add the events or the plots on
servers without a shared storage: `run.log_artifact` writes to a folder, and the server takes files of running runs only
(`docs/no-shared-storage-audit.md`).

## Piece 3. One time for the card
A control, `moment: {run, time, side?, recording?}` (`viewers/moment.js`), next to `media_step`. It moves only the card of that run. It can't be called
`time`: controls are spread over the viewers' options, and the recording's own `time` would be replaced (checked).
- `side: reference` for an event that is gone: its time is in the reference's recording. It goes there, and the new one to the same time
  since its start, or to the same timestamp when people picked **Same timestamps**. A/B shows the reference.
- `recording`, for runs with several: `drive` for *drive.mcap*, *drive.events.jsonl* and *drive.series.json*. Their times start with each file.
- An event in both that moved: both recordings go to the new run's time, as they are synced. The list says when it *was*.

| Viewer | Follows a click | How |
|---|---|---|
| Recording | Yes | `seek(seconds, side)`: start of `message_log_time` (`log_time` in an .rrd) + time, through `setTime`. The reference follows with the sync we have |
| Topics | Yes, and a click on a plot sets the time | The cursor of `media_step`, on the time axis, for series that say that their axis is time (`by_time_since` of `SeriesWriter`). The card shows `<name>.series.json` next to `<name>.mcap` without configuration, for the runs of `qa run` too: qaboard.yaml names the topics |
| Videos, Plotly figures, CSV, trajectories | No | We don't know that their time is this one, and we don't guess. An option could say it later, if people ask |

**Clicks move everything; playing doesn't.** While a recording plays, the plots' cursor stays. Each `setTime` took 65 to
100 ms here, so a live cursor would stutter. Pausing the recording could move the cursor later, if people ask.

## How it fails
| Case | What happens |
|---|---|
| No clock (a timeline of steps, or an .rrd without `log_time`) | Events show, clicks don't move the recording. Nothing says why: MCAP files always have one, and Rerun's SDK writes `log_time` unless it's told not to |
| Two clocks (simulated time in headers, wall time in the log) | We use the log time everywhere. Pairs are by name, so a slower simulation doesn't make everything new |
| Recordings that start at different points of the scenario | The panes are off by that much, as today. Pairs still show both times |
| A topic missing in the new run | No metric, a warning in `qa` and in the run's log. The gate then fails: "no values of..." |
| A topic missing in the reference | The plot shows the new run alone |
| Thousands of log messages | Repeats are merged, then the 1,000 limit. The list can't say "1,000 of 12,345": the format has no place for the total. A would have to add it |
| A file cut by a crash | Read up to the cut (checked: the messages before it come out). An event at the end says so |
| A click while the file loads | `setTime` accepts a time that isn't loaded yet. `seek` doesn't clamp to the timeline's end, as `initialTime` does. It waits for the file, also when people must open it or when it's closed off screen, and never opens it |

## Left out on purpose
A query language. Editing or commenting events. A lane of events drawn inside Rerun (its API has no call for it). Clips
around an event. Decoding on the server. Foxglove's API. Offsets moved by hand.

## The work
| | A. `qa` reads recordings | B. The list | C. One time |
|---|---|---|---|
| Files | new `qaboard/recordings.py`; `series.py`, `upload_command.py`, `qa.py` (`postprocess_`), `pyproject.toml`, the schema, `tests/fixtures/events/`, `file-types.json`, docs, skills | new `webapp/src/viewers/events/`; `fileTypes.js`, `runView.js`, `OutputViewer.jsx`, `qaboard/evidence_outputs.py` | new `viewers/moment.js`; `events-viewer.jsx`, `events/EventsList.jsx`, `runView.js`, `series.jsx`, `recording-viewer.jsx`, `rerun/RecordingViewer.jsx`, `rerun/sync.js` |
| Size | Medium | Small to medium | Medium |
| Main risk | Real logs with types we didn't try | A wall of warnings from noisy stacks | It edits the files of `claude/recording-viewer` |

**For B**: files are recognized without configuration only for runs of `qa upload` and the SDK (`with_run_files`). Show events for
`qa run` too, when the file reads as events: done, the card reads the file first (`useEventFiles.js`).

**C was tried** on two simulated Nav2 runs with their `/rosout`, in Chromium with CPU rendering.

**A was tried** on public logs: Nav2 in simulation, drones, a mobile manipulator (ROS 2), three ROS 1 bags. See `docs/todo/cli-sdk.md` for what wasn't.

## Choices to confirm
1. **"Events"**, the word robotics teams, Foxglove and SignalFlag use, rather than a word of ours.
2. **An optional install.** It adds protobuf, which many robots' environments pin. `qa` prints the command.
3. **Errors in a log don't fail the gate by default.** We show the count, and the project writes the rule.
4. **`.bag` and `.db3` are converted**, and only the MCAP is sent: the viewer can't open the original. With a shared storage, `qa run` leaves both.
5. **Events and plots on past runs, without a shared storage**: later, with re-scoring (`docs/evals-and-reviews-plan.md`). Metrics alone answer most of it now.
