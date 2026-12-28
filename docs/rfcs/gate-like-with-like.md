# RFC: a gate that compares like with like, and is easy to set up

Status: built, December 2026 (`qaboard/gate*.py`, `backend/backend/compare.py`, the Quality page). Where the code decided otherwise:
["As built"](#as-built). Docs: `website/docs/quality-gate.mdx` and `quality-gate-reference.mdx`. Extends
`docs/rfcs/gate-scopes-and-comments.md` and `docs/rfcs/project-admin.md`. Not here: keeping verdicts on the server, noise
measured from history (`docs/quality-ledger-plan.md`).

## Why
A commit whose tests are all 5% worse, with `max_regression: 1%`, passed the gate when it also did one of these. People do
them by accident; a coding agent told to get CI green can do them on purpose.

| The commit also... | Before | Now |
|---|---|---|
| drops the hard configurations | passes | fails, and names the tests that didn't run |
| adds easy inputs, whatever the `aggregate` | passes | fails |
| renames every input | passes: "the reference has no values" | undecidable: no test in common |
| stops returning the metric where it's bad | passes | fails |
| returns NaN where it's bad | passes | fails |
| points `gate.reference` at a worse commit | passes, silently | said with the loosened rules |

And setting a gate up took guesses: which metrics, which limits, and whether they would have failed last month's commits.

## 1. What the gate compares
- **Limits on changes** (`max_regression`, `max_change`, whatever the `aggregate`, `sum` too) are over **pairs**: each new run
  that returns the metric, and the reference run it's matched with (`tests[]` of `/compare`, the Metrics diff's pairs). A
  reference run matched with several new runs counts as often, like in the Summary. New runs without a pair don't count.
  Computed by `qa` from `tests`: it works with older servers, whose `median` stays in the answer for older `qa`.
- **`min` and `max`** are about the commit alone: over all its runs that count.
- **Failed runs** as before: `counted_tests`, `count_failed_runs`.
- **Pairs that aren't the same test** (`reference_mismatch`: other configurations, parameters or platform) count, and the check's
  note says how many: *3 of 40 runs are compared with other settings*.
- **No pair at all** while the reference has values of the metric: `unknown`, "no test in common with the reference". Only a metric
  that the reference doesn't have is skipped.
- **A value that's gone**: a run that worked, whose reference run has the metric, and that doesn't return it or returns NaN or
  infinity. It fails the metric's rules on changes, and names the runs. `missing_values: ignore` in the rule allows it, for
  metrics that only some runs return (the time to reach a goal).

### Tests that didn't run
The server lists the reference's runs that no new run is matched with, and that aren't the same test as one that is (seeds,
reruns): `reference_only: [{id, public_id, test_input_path, test_input_database, label, platform, configurations,
extra_parameters, batch, metrics}]`. Finished runs that worked only, no tuning iterations. `metrics`: the numbers of the metrics asked.
- The gate always says it, under the table, in the comment and in the JSON (`missing_tests: {count, tests}`): *2 tests of the
  reference didn't run: ...*. For a rule with a scope, only the tests in its scope matter to its note.
- `max_missing_tests: 0` makes it a limit. Default: none, as people remove tests for good reasons and some CI jobs run a part of
  them. Owners set it for the project, where a commit can't change it. With an older server, a limit is `unknown`.

### Without a reference
`min`, `max`, `max_failed_runs` and `max_missed_runs` don't need one. When only the reference is missing, checks that need it are
`unknown`, the others are decided: one that fails fails the gate, and a gate with only such rules can pass. New runs still running: undecidable.

## 2. Rules for more uses
```yaml
gate:
  reference: main
  max_missing_tests: 0
  rules:
    - {metric: [psnr, ssim], max_regression: 1%, per_test_max_regression: 5%}   # several metrics, or patterns: "latency_*"
    - {metric: latency_p99, per_test_max_regression: 10%, allowed_tests: 2}     # noisy: up to 2 tests may be over. Or 5%
    - {metric: unsafe_actions, per_test_max: 0}                                 # no run, not the median
    - {metric: latency, max: 12, platform: "jetson-*", configuration: low-light}
    - {metric: memory, max_regression: 10%, reference: last-release}            # and against the last release
    - {metric: flicker, max_regression: 2%, on_fail: warn}                      # says it, doesn't fail
```
- **`metric`** takes a name, a list, or shell patterns. Expanded once the numbers are there, on the metrics of the new runs and of
  the reference's; a pattern that matches nothing fails, like a name nobody returns. A list is one rule per name.
- **`per_test_min`, `per_test_max`**: limits on each run. (`max: 0, aggregate: max` still works.)
- **`allowed_tests`**: with per-test limits, how many tests may be over: a count, or a percentage of the tests compared (rounded
  down). The tests over the limit are still listed.
- **`configuration`**, **`platform`**: scopes, like `input`. A configuration is matched by its name; those that are objects by `key=value`.
- **`reference`**: another reference for this rule, a branch, shared milestone or commit (designed in PR #678). One `/compare` per
  label and reference. `--reference` only replaces the gate's. Missing: its rules are `unknown`, with its name. Same table, marked
  `[vs last-release]`. JSON: the check's `reference`, and `references: {name: {id, type, runs, status, url}}`. An error on `min`/`max` kinds.
  `max_missing_tests`, bit accuracy, failed runs keep the gate's reference. A changed rule reference is listed, and isn't looser.
- **`on_fail: warn`**: the check's status is `warn`, the verdict doesn't change, the output says so. For new rules, before they block.
- The project's rules take all of them. Older `qa` refuse keys they don't know: they ask to upgrade, never half-apply.
- **Looser** (`rules_changes`): `on_fail: warn` where it failed, more `allowed_tests`, `missing_values: ignore`, a higher or no
  `max_missing_tests`, a label no longer checked. A changed `gate.reference` is listed as looser: reviewers should look.

## 3. Setting it up
- **`qa gate --init`**: a `gate:` section to paste, or `qa gate --init >> qaboard.yaml`, from the project's results: its key metrics,
  which way is better, limits above what they usually move by. Each rule has a comment with why. Only YAML on stdout. Refuses
  when there's a `gate:` section already.
- **`qa gate --explain`**: each rule in a sentence, and what's wrong with it: unknown metrics (did you mean), no known direction,
  batches that aren't in the batches files, medians of 0/1 metrics. Needs no results nor server; says more with one. Exits 1 on errors.
- **`qa gate --backtest 20`**: the rules on the reference branch's last 20 commits, each against the one before: which would have
  failed, on what, and per rule how close it came. The way to choose limits. Always exits 0 when it could read them.
- **`--allow-undecidable`**: exit 0 rather than 2, for a project's first pull request, and CI without "allowed exit codes".
- **`--junit gate.xml`**: the checks as a JUnit report, that GitLab, Jenkins, Azure... show on the pull request.
- **Messages** say what to do next: the did-you-mean, the YAML to write, and the runs to open first.

## Compatibility
- New `qa`, older server: pairs work. `reference_only` is absent: missing tests aren't said, a limit on them is `unknown`.
- Older `qa`, new server: unchanged, all it reads is still there.
- **Verdicts change**: commits that run other tests than their reference, lose values, or return NaN can fail where they passed; those
  whose reference had other tests can pass where they failed. In the release notes.

## As built
What the code does that the sections above don't say, or say otherwise:
- **Limits on values** (`min`, `max`, `per_test_*`) don't fail for lost values: they're said. They fail for runs whose logged series ended NaN or
  infinite (`not_finite` in `/compare`), whatever the last finite value.
- **`missing_values: ignore`** and no run with a value on both sides: `unknown`, not a pass.
- **New tests** are said too, with how many (`new_tests` in the JSON).
- **Added runs are new tests** (`with_new_tests` in `qaboard/gate_checks.py`), not pairs with other settings: the run's reference run is
  already the same test as another run of the commit, that worked. Only `qa` does it: the Metrics diff compares them with the closest run.
  To hide a regression, a commit could rename its bad runs. So they stay paired when one test of the reference on this input has no run of its
  own that worked (it may be the renamed one), and for the metrics that one of those runs lost. With an older server, which doesn't say
  which tests are missing, they stay paired. Bit accuracy and lost values follow the same pairs. A run that is the same test as its reference run
  is always compared.
- **The same path in two databases**: a run goes with its own database's, in `/compare` as in the web app (`tests/fixtures/matching.json`), even with other
  settings. With another's when its own has none: databases move.
- **Renamed configurations** go with the closest name, that can be another test's when several are renamed at once: `a`, `b` → `x`, `y` say nothing of which is
  which. The gate then fails, or passes, for the difference between two tests, and says how many runs have other settings. We don't guess from the
  results: a regression would choose its reference.
- **A metric without a direction, that a pattern matches**: its check is `unknown` when it moved more than the limit either way, else a pass. An
  error, as when a rule names it, would stop every rule for a metric that nobody thought of. Same for a limit in another unit.
- **`require_bit_accuracy: strict`**: also fails when one of the reference's files is missing. `true` only says it, unless none is left. New files
  never fail.
- **Looser**: a changed `project.reference_branch` counts like `gate.reference`. A rule that goes because a pattern as strict covers its metric
  doesn't.
- **An `unknown` check of a rule with `on_fail: warn`** doesn't make the gate undecidable.
- **`--init`** falls back to the reference branch's latest results, takes at most 8 key metrics (4 when nobody chose them), and writes
  `max_missing_tests: 0` when the last commits all ran the same tests, else as a comment that says why.
- **`--backtest`** leaves out rules with their own `reference`: we don't know what the release was then.
