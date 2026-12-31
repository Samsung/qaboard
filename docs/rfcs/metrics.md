# RFC: metrics that are easy to define, and the few that matter

Status: **accepted**, December 2026. Steps 1 to 3 and 5 of "Order of work" are done, the others aren't started. The bugs found by the
audit that needed no design decision are fixed; the others are in `docs/todo/`.

## Summary
1. **A metric is described where it's computed.** One set of fields, written the same way in Python and in
   *metrics.json*.
2. **The metrics that matter are one ordered list, the project's key metrics.** It replaces `default_metric`,
   `main_metrics`, `summary_metrics` and the `dashboard_*` lists. Code can suggest it, the project's owners decide.
3. **The Quality gate page becomes Quality**: one table of the project's metrics, with their latest values, which are
   key, and which block a change.
4. **Texts become a real kind of value** (labels), and links stop being metrics.
5. **The database keeps only the headline numbers.** Details stay in files, and a metric can point to its file.

## What we have
### Three lists that do more than they say
| Set in the metrics file | What it decides |
|---|---|
| `default_metric` | The number in rows of commits and batches, on home and people's pages; the value in the reference picker; how runs without reference are sorted |
| `main_metrics` | Tables, run cards, the branch's chart, emails, `qa mcp`'s history; what Trends offers |
| `summary_metrics` | The Summary, **and which runs count as "Regressed"** |
| `dashboard_metrics`, `dashboard_evolution_metrics`, `dashboard_breakdown_by_tag` | Trends only |

- **They decide verdicts.** `attention_metrics` (`webapp/src/selectors/attention.js`) judges runs on `summary_metrics`,
  else `main_metrics`, else the default, else all the declared ones. Adding a metric to a display list changes which
  runs are regressions, and nothing says so.
- **Declaring metrics in code replaces none of them.** Without lists, rows of commits show no number and the branch's
  chart says "No metrics to plot", however well the metrics are declared.
- **Without lists, each page guesses in its own way**: 11 different rules (the 8 that changed most, the first 6, up to
  20 columns, 4 by patterns in their names...). The same project shows other metrics on each page.
- **One default metric rarely exists.** An image pipeline has at least a quality metric and a run time.
- People's own picks in the Summary and Trends are lost when they reload.

### Definitions
- They live in the metrics file (sent whole with every run), in code (`Metric`, `define_metric`) and in
  *metrics_definitions.json*. The same omission means two things: without `smaller_is_better`, a file says "smaller is
  better", code says "we don't know".
- The project keeps the definitions its reference branch sent, forever: metrics that were removed stay, and a partial
  definition replaces a complete one.
- **A commit said which way is better for its own gate** (fixed, step 1). With an owner's rule "psnr: no regression over
  1%", a change that also flipped `smaller_is_better` in the code passed with a worse PSNR, and nothing reported it.
- A limit can be written in 7 places (target in the file, target in code, `target_passfail`, the gate's min/max in
  *qaboard.yaml*, project rules, `max_missed_runs`, a tuning's objective). Nothing compares them.

### Values
- Nested dicts are kept, flattened or refused depending on the way in (`run()`, `run.log`, `log_metrics`, `qa upload`).
- Texts can't be filtered, grouped, counted or summarized, and never count as a change. Booleans show as 0 and 1.
- Badges and links ("rich metrics") are dicts among the metrics: each reader of metrics has to skip them.
- A metric made of several numbers (p50/p90/p99, AP per class, mean and spread) is several unrelated metrics.

### What is right, and stays
- Few numbers per run in the database, the rest in files with viewers. Series logged from code are one file.
- Definitions next to the code, merged field by field with the file's.
- Runs that failed, runs that miss their targets and metrics are three different things.

## Proposal
### 1. One way to describe a metric
```python
from qaboard import Metric

def run(context):
    return {
        "psnr": Metric(31.2, label="PSNR", suffix=" dB", smaller_is_better=False, target=30, key=True),
        "runtime": Metric(1.4, suffix=" s", smaller_is_better=True, key=True),
    }
```
From any language, *metrics.json* takes the same fields, with a `value`:
```json
{
  "psnr": {"value": 31.2, "label": "PSNR", "suffix": " dB", "smaller_is_better": false, "target": 30, "key": true},
  "runtime": 1.4
}
```
So there is one file to write, not two; *metrics_definitions.json* is still read. `qa` separates values from
definitions, as it does for `Metric`: what is stored doesn't change.

- **Patterns** for families of metrics: `define_metric("ap/*", suffix="%", scale=100, smaller_is_better=False)`. `qa`
  resolves them before it sends anything, so the server doesn't know about them.
- **One function for every way in** (`run()`, `run.log`, `log_metrics`, *metrics.json*, `qa upload`), with one table of
  rules in the docs: nested dicts become `a/b`, NaN becomes null, long texts are refused with a message that says to
  save a file.

As built in step 4 (`normalize` in `qaboard/metrics.py`):
- Long texts are cut to 500 characters, with that message, not refused: `log_metrics()` did it already, and losing the end
  of a text is better than losing it.
- Lists stay in what `run()` returns, as JSON that no chart shows: projects may read them back. `log_metrics()` and `qa upload`
  refuse them, as before.
- A dict with a `value` and none of the fields, `{"value": 3, "std": 0.1}`, is a dict of metrics: nothing is lost.
- Patterns also work in *metrics_definitions.json*. Only `*` is special: benchmarks have names like `BM_sort[8]`.
- `run.log()` keeps NaN in the series, where it shows as a gap.

### 2. Key metrics
One ordered list. The first ones show where there is little room: the number of a row of commits is the first key
metric, and wider rows show up to 3.

Where it comes from, the first that exists:
1. the **project's setting**, edited on the Quality page;
2. metrics with **`key=True`** in code, in the order `run()` returns them;
3. the old lists, for projects that have them;
4. one automatic choice, the same on every page: declared metrics with a direction, then those that changed most.

As built in step 2, the automatic order is: pass/fail targets, goals, a direction, declared, undeclared. Only the Summary,
which has the numbers, puts first those that changed most among metrics as important. The old lists make one:
`default_metric`, then `main_metrics`, else `summary_metrics`. Two keep a role until later steps: `summary_metrics` alone
decides verdicts until `tolerance` exists (step 5), and the `dashboard_*` lists are Trends' until the setting (step 3).

As built in step 3, key metrics (the owners', else the code's) replace every old list, verdicts and Trends included. Two
things differ from the above:
- `key=True` metrics are in the automatic order, not `run()`'s: JSONB doesn't keep it, and a rank stored per run would
  have commits rewrite the project's definitions in turn.
- A key metric that a batch doesn't have is skipped: rows show the first one their runs have, not an empty number.

Why both a setting and code: code alone gives each branch its own list, and Trends needs the same one over time. A
setting alone means that a new project shows nothing until someone opens a settings page. On a commit's page, key
metrics that only its code declares show after the project's, tagged **new**.

**Verdicts say what they're based on**: "Regressed, on 3 key metrics", with a link to them. Metrics that aren't key can
be worse without making the run a regression, and are listed as "also changed".

One thing a single list loses: today a noisy run time can be in the tables but not in the summary, so that it doesn't
make every run a regression. A **`tolerance`** field (`tolerance="5%"`: smaller changes aren't changes) says it better,
and the Metrics diff and the gate need it too.

### Tolerance, not noise {/* #tolerance */}
The two answer different questions:
- **Noise is a fact, measured**: would this change appear with the same code? It depends on the machine, the inputs and
  the number of runs.
- **Tolerance is a decision, by owners**: how much worse do we accept? It depends on the product. A deterministic PSNR
  has no noise, and −0.01 dB still isn't worth a review. A run time can have 8% of noise and a tolerance of 2%: then
  it needs more runs, not a looser limit.

So **`tolerance` is the only setting, and it decides**: smaller changes are "within tolerance", not better nor worse, in
colors, verdicts and lists. **Noise is never a setting.** Where we can measure it (the spread benchmark files report,
the reference branch's history, repeated runs), it's shown next to the tolerance to help choose it: "the same code
moves by 0.8%: a tolerance of 0.5% will report changes that aren't".

- `max_regression` stays: it's what blocks. Between the tolerance and the limit, a change is worse and passes. The Quality
  page points out a limit below the tolerance.
- What it doesn't do: a tolerance against a moving reference lets quality drift, ten commits at −0.9% each. `min` and
  `max` rules catch it, or a milestone as the reference. Knowing the noise wouldn't help either.
- The noise of one test isn't the noise of the median over the tests: say which one a number is about.

As built in step 5:
- `"2%"` is relative to the reference, `"0.1 dB"` in the unit we show, `0.05` a value like those runs return (like `target`):
  −0.05 dB is how people think of a PSNR, and percentages mean nothing around 0. **The gate's limits are written the same
  way**, with the same code (`qaboard/tolerance.py`): `max_regression: 0.05` isn't 5% anymore. `qa gate` warns about those it
  could have been.
- How much a metric changed has one rule too, `diff_cell` in `webapp/src/utils/compare.js`: relative to the reference's
  magnitude, and nothing relative from 0. Whether it matters is `change_direction`, next to it: the tolerance decides, else 1%.
- **The gate never uses it**, it only says "within tolerance". Tolerances come from the commit too: one that raised its own
  would pass. A rule limited to the tolerance would need the owners' only (`docs/todo/webapp.md`).
- The same tolerance judges each test and the number over the tests.
- A goal (`target`) newly missed by less than the tolerance isn't a regression. Pass/fail targets are still missed.
- Next to it, the Quality page shows the median change between the reference branch's commits, not the spread that
  benchmark files report: every project has a history. It includes real changes, so it reads "moves by", not "noise".

### 3. The Quality page
**Admin → Quality gate** becomes **Quality**. Everyone who can read the project sees it, owners edit.

| Key | Metric | Better | Latest on `main` | Target | Blocks a change |
|---|---|---|---|---|---|
| ★ 1 | PSNR | higher | 31.2 dB · 18 runs | ≥ 30 dB | if worse by 1% |
| ★ 2 | Runtime | lower | 1.4 s · 18 runs | – | if over 2 s |
| ☆ | Verdict | – | ship 16 · hold 2 | – | – |
| ☆ | Frames | *not declared* | 240 · 18 runs | – | – |

- It answers "what do we measure, how are we doing, what do we require" in one place. Rows drag to order key metrics.
  **Blocks a change** adds a gate rule from the row, so nobody types a metric's name.
- It points at problems: a rule on a metric that no run returns, a limit looser than the target, a key metric without
  direction, a direction that differs from the owners'.
- The gate's other settings (failed runs, bit accuracy, expected batches) stay below the table.

**Storage**: a section `metrics` in `project_settings`, next to `gate` and `agents`:
`{"key": ["psnr", "runtime"], "definitions": {"psnr": {"smaller_is_better": false}}}`. No migration. Not inside `gate`:
released versions of `qa gate` refuse keys they don't know there. The key metrics keep their order because they're a
list: PostgreSQL's JSONB doesn't keep the order of an object's keys.

**The table is computed when the page opens**, from the runs of the latest finished CI batch of the reference branch.
Nothing more is stored. Measured on the development database: 14 ms for 100 runs with 100 metrics, 142 ms for 1000
runs. Over 1000 runs, it takes 1000 and says so.

**Direction**: owners' rules use the project's direction, from this section, else from the reference commit, never from
the commit under review. This closes the hole above. Done with the reference commit's; the section comes with step 3.
The commit's own rules follow the commit, and the gate reports the change like a looser rule.

As built, the owners' direction wins for the commit's own rules too, and in colors, comparisons and targets: one answer
to "which way is better" everywhere.

**Definitions of the project** stay a merge of what the reference branch sent: with only the latest batch's, the metrics
of a nightly batch would lose theirs after each CI run. The Quality page reads the latest batch's, so removed metrics
aren't in it.

### 4. Kinds of values
| Kind | Example | Over the runs of a commit | A change |
|---|---|---|---|
| Number | `31.2` | average, median or sum | better or worse, by its direction |
| Check | `True` | share of runs that pass | pass → fail is worse |
| Label | `"ship"` | count per value | better or worse if its values are ordered |
| Link | `run.log_link("Model card", url)` | not a metric | never |

Labels declare their values, best first, with the colors we already have for `intent`:
```python
define_metric("verdict", values={"ship": "success", "review": "warning", "hold": "danger"})
```
Then ship → hold is a regression, tables color the cells, filters offer the values, and Trends stacks the counts. A
label that isn't declared gets filters and counts only, up to 20 different values; over that it's plain text. Values
are stored as today, as JSON strings. Badges with links keep working, shown with the run's links.

### 5. Metrics made of several numbers
- **Families by name**: `latency/p50`, `latency/p90`, `latency/p99` show as one folded row, *latency*, with its key
  metric or else its first as the headline. Tables, the gate and Trends still see plain numbers.
- **Details in a file**: `Metric(p99, details="latency.plotly.json")`. Clicking the metric opens that output of the run
  next to the reference's, with the viewer it already has.

These add nothing to the database. The docs should give the rule: *a number you would put in a pull request's
description is a metric; what explains it is a file*.

### 6. Docs
*Metrics* becomes a page that goes from simple to detailed: return a number → say which way is better → mark the key
ones → set the limits → details in files. The same example in Python and in *metrics.json*, side by side. The lists of
the metrics file move to a "Projects with a metrics file" page.

## Order of work
| Step | What | Size |
|---|---|---|
| 1 | Direction of owners' rules from the reference (**done**, for the targets of their limit on missed targets too: `direction_changes`, `target_changes` in `qaboard/gate/command.py`) | S |
| 2 | One function that picks the metrics to show, used by every page, emails and `qa mcp`; old lists as input (**done**: `webapp/src/metrics/keyMetrics.js`, `qaboard/key_metrics.py`) | M |
| 3 | `project_settings.metrics`, the recap endpoint, the Quality page, `key=True` (**done**: `backend/backend/metrics_recap.py`, `webapp/src/projectAdmin/MetricsTable.jsx`) | L |
| 4 | *metrics.json* with fields, patterns, one normalization; the docs page (**done**: `normalize` in `qaboard/metrics.py`, `website/docs/metrics-file.mdx`) | M |
| 5 | `tolerance`, in the web app, the compare API and the gate, set in code or on the Quality page, with what the metric usually moves by next to it (**done**: `qaboard/tolerance.py`, `webapp/src/utils/tolerance.js`) | M |
| 6 | Labels and checks | L |
| 7 | Families, `details=` | M |

Each step is useful alone. Steps 1 to 4 are the redesign the audit asks for; 5 to 7 can wait for a project that needs
them. Metrics files keep working throughout: `qa doctor` suggests the move once step 3 is released.

## Considered, and not proposed
- **Key metrics only in code.** Simplest, but Trends and the gate need one list for the project, and changing a
  priority shouldn't need a commit.
- **Key metrics only in the settings.** Not versioned with the code, and nothing works before someone opens the page.
- **A table of metrics in the database** (one row per run and metric). Faster aggregates, but it makes storing
  thousands of metrics look fine. The JSONB column is fast enough for what we show.
- **A value with its bounds** (`{"value": 12, "low": 11, "high": 13}`). Useful to tell noise from change, but every
  reader of `outputs.metrics` expects a number. To design with measured noise in `docs/quality-ledger-plan.md`.
- **A `noise` field next to `tolerance`.** Two thresholds for one verdict, and people would type a tolerance in it: see
  "Tolerance, not noise".
- **Removing the metrics file.** Projects have used it for years, and it costs little to read.

## Decisions
All accepted as proposed.
1. **Who wins when the settings and `key=True` disagree?** Proposed: the settings, and the page shows the difference.
2. **Do verdicts depend on key metrics only?** Proposed: yes, said on the page. The alternative, any declared metric,
   finds more and is noisier until `tolerance` exists.
3. **A commit that flips a direction the owners rely on: warn or block?** Proposed: judge with the project's direction,
   and warn, like looser rules (`on_looser_rules`).
4. **Is the gate's page the right home?** Proposed: yes, renamed Quality, with the same URL. It is under Admin today,
   which hides it from the people who should read it: it could also be linked from Trends.
