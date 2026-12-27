# QA-Board 2.2.0

Commit pages now say in a sentence or two what got better or worse, and where. You choose the metrics that matter and how much they may move before it counts. Quality gates take new kinds of rules, and limits in the metric's own unit. `start_run()` and the Runs page are no longer experimental. Coding agents can compare any two files through `qa mcp`, and `qa` reads robots' recordings and their events.

It has everything since 2.1.0 (December 24, 2026), for `qa` (`pip install --upgrade qaboard`) and for the server: images are tagged `<service>-2.2.0`, and the Helm chart is version 2.2.0.

**Upgrade `qa` in your CI.** With 2.1.0, a commit that turned a metric's `smaller_is_better` around, or lowered its target, in code, could pass the project's [gate rules](https://samsung.github.io/qaboard/docs/quality-gate#project-rules). The rules now keep the reference's direction and targets.

## Before you upgrade `qa`

- **Gate limits without a unit are now in the metric's unit.** `max_regression: 0.05` meant 5%. It now means 0.05, as the metric is measured. Write `5%` if you meant a percentage. `qa gate` warns about plain limits below 1 ([rules](https://samsung.github.io/qaboard/docs/quality-gate#rules)).
- **`qa check-bit-accuracy` compares with the commit you started from:** on a branch, it now uses the merge base with the reference branch, not that branch's latest commit. To keep the old behaviour, set `bit_accuracy.compare_with: latest` in *qaboard.yaml*, or pass `--compare-with latest` ([which reference](https://samsung.github.io/qaboard/docs/bit-accuracy#which-reference)).
- **Metrics follow the same rules from every source:** nested dicts become metrics like `latency/p99`, NaN becomes `null`, and texts are cut at 500 characters. Update scripts that read dicts or long texts from metrics ([values](https://samsung.github.io/qaboard/docs/computing-quantitative-metrics#values)).
- **`qa inputs add` sends what your entrypoint's `metadata()` returns.** Use `--no-metadata` when it's slow, or when it would download inputs from a bucket.
- **`qa upload` keeps your metrics file's definitions:** labels, units and targets that come with test reports, benchmarks and evals no longer replace yours.

Also check:
- **Averages instead of medians:** the Summary, Trends, emails and `qa mcp` now show a metric's average over the runs. Declare `aggregation="median"` to keep the median, or the new `"geomean"` for runs of very different sizes. `qa gate` still checks medians by default ([aggregation](https://samsung.github.io/qaboard/docs/computing-quantitative-metrics#fields)).
- **The Summary compares input by input:** runs without a reference run are left out, and a line says how many, so some numbers move, in `qa mcp` too. **All runs** counts them all, and a menu chooses how runs make one number ([Summary](https://samsung.github.io/qaboard/docs/user-guide/metrics#summary)).
- **Failed runs no longer count** in the Summary, `qa mcp` and the gate's medians, like in Trends. **The gate's verdict can change** if you allow failed runs with `max_failed_runs`. Turn on **Count failed runs** above the Summary, or [for the project](https://samsung.github.io/qaboard/docs/user-guide/project-gate#count-failed-runs) ([failed runs left out](https://samsung.github.io/qaboard/docs/user-guide/metrics#failed-runs-left-out)).
- **Plots are drawn on the reference's axes** unless they would hide each other. `side_by_side: true` in *qaboard.yaml* now only sets the view people see first ([plots](https://samsung.github.io/qaboard/docs/viewers#plots)).
- **Scripts that call `/api/v1/projects`:** it answers about 5 times faster on servers with hundreds of projects, and its `total_commits` can be a minute old.

## Before you upgrade the server

- **Who updates a project's configuration:** a new setting, `projects.configuration_from`, is `anyone` on existing servers. Commits of the reference branch that are sent with people's own tokens then update the project's integrations and reference branch again. To keep 2.1.0's rule (only owners, service accounts and verified CI jobs), set it to `verified` ([who updates configurations](https://samsung.github.io/qaboard/docs/backend-admin/project-access#who-updates-configurations)).
- **Two database migrations,** both small: the branches and tags of commits, and the owners of input files. After the upgrade, the jobs worker fills them in the background, within a day or so on large servers. Pages stay right meanwhile.
- **`qa mcp`'s `compare_files` reads URLs:** files on the internet by default, never those of your own network. List hosts in `QABOARD_MCP_URL_HOSTS` (`mcp.urlHosts` in the chart) to allow some, or set it to `none` to turn URLs off ([URLs](https://samsung.github.io/qaboard/docs/backend-admin/mcp-clients#urls)).
- **Your own nginx configuration:** copy the new `services/nginx/conf.d/qaboard-robots.conf` next to the others. `snippets/qaboard-app-headers.conf` now uses its variables, and nginx won't start without them. It keeps settings and administration pages out of search engines. The images and the chart already have it.
- **Your own *uwsgi.ini*:** remove `max-requests`. It dropped requests now and then, with a 502 error, when a process restarted.

## What's new

### For people looking at results
- **What changed, in words:** a commit's page starts with what got better or worse, where, and the run to open first. A tuning says which parameters are best ([commit page](https://samsung.github.io/qaboard/docs/user-guide/commit-page#messages)). `qa gate` and its pull request comments say the same ([comments](https://samsung.github.io/qaboard/docs/quality-gate#pull-request-comments)).
- **The Runs page:** sort by a metric over every run of the time window, group runs by commit, experiment, person, parameter or version of the code to read their mean ± spread over several seeds, and delete the runs you don't need ([runs](https://samsung.github.io/qaboard/docs/user-guide/runs#groups)). One switch goes between Runs, Batches and Commits.
- **Code that wasn't committed:** runs with uncommitted changes show the lines that matter most, and two experiments show what differs between their changes, line by line ([local changes](https://samsung.github.io/qaboard/docs/user-guide/local-changes#compare)).
- **Pick references in one place:** a commit's branch, recent batches and milestones, with a search. Several references get a row each in the Summary ([references](https://samsung.github.io/qaboard/docs/user-guide/comparing-results#picking-a-reference)).
- **New viewers:** CSV and TSV files as curves or as tables matched by a key, arrays, NetCDF, FITS and GeoTIFF with their differences in their own unit, pprof profiles as flame graphs, S-parameters and circuit simulations as curves ([viewers](https://samsung.github.io/qaboard/docs/viewers)).
- **Compare images faster:** in Tiles, hold <kbd>Space</kbd> to see the reference's image. Images no longer have thin lines where a PNG's tiles meet.
- **Text against a ground truth:** transcripts, OCR and translations mark the wrong, missing and extra words ([ground truth](https://samsung.github.io/qaboard/docs/viewers#text-ground-truth)).
- **Do more from <kbd>Ctrl</kbd> <kbd>K</kbd>:** go to the next regression, show only the failed runs, open a view ([command palette](https://samsung.github.io/qaboard/docs/user-guide/finding-results#command-palette)). Added to a phone's home screen, QA-Board opens like an app.

### For coding agents
- **Compare any two files** (experimental): give `qa mcp`'s `compare_files` two paths, on your computer or in the storage you share with QA-Board, or two URLs. No project or run is needed. Images show where they differ, benchmarks and test reports open in their viewers in the conversation, and the rest is a diff ([compare two files](https://samsung.github.io/qaboard/docs/mcp#compare-files)).
- `qa mcp` also tells agents about events in robots' recordings, trajectories and what changed on a commit page.

### For projects and scripts
- **`start_run()` and the Runs page are no longer experimental.** Projects without a CI work too: an experiment is compared with its previous runs, or with the reference's CI results when there are some ([default reference](https://samsung.github.io/qaboard/docs/user-guide/comparing-results#the-default-reference)).
- **Key metrics and tolerances:** star the metrics that matter in **Admin → Quality**, or `key=True` in code. `Metric(runtime, tolerance="5%")` says which changes are too small to count ([tolerance](https://samsung.github.io/qaboard/docs/computing-quantitative-metrics#tolerance)).
- **More quality gate rules:** for some inputs (`input: metals/*`), on a percentile, a sum or the geometric mean, in both directions (`max_change: 0.1%`), and in the metric's unit (`max_regression: 1 dB`). Rules on the max or min name the run that broke them ([rules](https://samsung.github.io/qaboard/docs/quality-gate#rules)).
- **Robots' recordings** (experimental): `qa upload drive.mcap` reads MCAP files and ROS bags, with `pip install "qaboard[recordings]"`. Events written in *events.jsonl* show as new, gone or changed since the reference ([robots' recordings](https://samsung.github.io/qaboard/docs/robot-recordings)).
- **Ready-made scores:** `qaboard.scoring` has BD-rate, the value where a curve crosses a threshold, NDCG and recall, and COCO's AP (`pip install "qaboard[coco]"`) ([scores](https://samsung.github.io/qaboard/docs/scoring)).
- **More ways to send results:** `qa upload --each-row results.csv` makes a run per row ([tables](https://samsung.github.io/qaboard/docs/upload-results#each-row)). `qa upload` reads promptfoo evals, BenchmarkDotNet, Catch2 and the load tests of k6, vegeta and Locust ([load tests](https://samsung.github.io/qaboard/docs/benchmarks#load-tests)). `run.log_volume()` saves 3D scans.
- **More CIs:** `qa` finds the branch in Azure Pipelines, Buildkite and Bitbucket Pipelines, and the source branch of pull requests in Travis CI and Jenkins. Commits keep every branch and tag the CI tested them on, so you can open a commit by its tag ([branches](https://samsung.github.io/qaboard/docs/ci-integration#branches)).
- **Peak memory as a metric:** `outputs: {system_metrics: [peak_memory, peak_gpu_memory]}`, to fail the gate when it grows ([system metrics](https://samsung.github.io/qaboard/docs/system-metrics#metrics)).
- **Storage quotas:** `qa` says what is left of a quota that is nearly full, and what to do about a file that is too large ([too large](https://samsung.github.io/qaboard/docs/storage/uploads#too-large)).
- **Inputs:** sort the Inputs page by file owner. `QABOARD_TLS_WARNINGS=false` hides the warnings about TLS certificates your site doesn't check.

## Other fixes
- Changes from a negative reference, or one close to 0, were wrong: a bit error rate going from 1e-6 to 2e-6 showed +9%. It's now +100%, and the quality gate sees it too.
- After a fast-forward merge, commits stayed on their feature branch and comparisons used an old reference. Runs sent from outside git could go to someone with a similar user name.
- `/api/v1/projects` failed for everyone when one project's saved configuration was empty or invalid.
- Runs killed by a scheduler say why, like *stopped by SIGTERM after 3 min 5 s*, and `start_run()` keeps your own SIGTERM handler.
- A *metrics.json* that a program writes during `start_run()` is no longer lost.
- Runs done again no longer count twice against a storage quota while they run.
- Project pages, lists of commits and commit pages open faster, most of all far from the server.

The full list, web app and administration included, is in the [release notes](https://samsung.github.io/qaboard/release-notes) and the [commits since 2.1.0](https://github.com/Samsung/qaboard/compare/v2.1.0...v2.2.0).
