# QA-Board 2.1.0

A run can now say that it worked but its result isn't good enough. The `qa` CLI, the Python SDK, quality gates and the web app all tell those runs from crashes. This release also fixes uploaded files that could go missing without an error, and makes commit pages open on what needs a look.

It has everything since 2.0.0 (December 12, 2026), for `qa` (`pip install --upgrade qaboard`) and for the server: images are tagged `<service>-2.1.0`, and the Helm chart is version 2.1.0.

**Please upgrade if your runs send their files to the server** (`storage: upload`, or no `storage` setting). With 2.0.0, nginx could drop files over 1 MiB while `qa` said they were sent. Upgrade the server, nginx included, then redo the runs that miss files. With a server that isn't upgraded yet, `qa` 2.1.0 says which files are missing, and fails in CI ([send results](https://samsung.github.io/qaboard/docs/storage/uploads)).

## Metrics: runs that miss their targets

- **Set a requirement on a metric:** `Metric(psnr, suffix=" dB", smaller_is_better=False, target=30, target_passfail=True)`. A `target` alone is still a goal that only colors values.
- **Or say why in words:** return `"missed": "no face found"` with your metrics, or call `run.missed("no face found")` in code that starts its own runs.
- **These runs aren't failures.** `qa run` and `qa batch` print what was missed and still exit with 0, and the metrics still count in the averages.
- **Decide what can be merged:** `max_missed_runs` in your [quality gate](https://samsung.github.io/qaboard/docs/quality-gate) limits how many runs may miss their targets. It's off by default.
- **Find them:** they come right after the failed runs on the commit page, in amber, with the reason. Filter runs with `status:missed`, or read `run.status` in Python. Emails and `qa mcp` say it too.

This needs both `qa` and the server on 2.1.0. Past results don't say what they missed: run them again to check them ([missed targets](https://samsung.github.io/qaboard/docs/computing-quantitative-metrics#missed-targets)).

## Before you upgrade `qa`

Some mistakes that used to pass now fail, so a CI job may turn red:
- **Unknown batches:** `qa batch xxxx` and `qa check-bit-accuracy xxxx` exit with 1 when `xxxx` is neither a batch nor an input.
- **Missing files:** in CI, `qa batch` fails when some of its runs' files didn't reach the server.
- **Exit codes:** a script using `start_run()` that calls `sys.exit(1)` now fails its run, and `qa postprocess` exits with 1 when the run failed.
- **Bit accuracy:** files without a hash no longer count as identical. `qa check-bit-accuracy` fails, and gates with `require_bit_accuracy` are undecidable: run those tests again ([files without a hash](https://samsung.github.io/qaboard/docs/bit-accuracy#files-without-a-hash)).
- **Wrong project name or URL** in *qaboard.yaml* always stops runs.
- **`qa run --output`** refuses a folder that has other runs inside, instead of deleting them.

Also check:
- **Scripts that parse `qa run`'s last line:** the metrics are now JSON, not a Python dict ([JSON output](https://samsung.github.io/qaboard/docs/using-the-qa-cli#json-output)).
- **Batches filtered on numbers:** `iso: '>=800'` now also matches `"800"` written as text, and no longer reads `true` as 1, so they may select more or fewer tests ([filter by metadata](https://samsung.github.io/qaboard/docs/batches-advanced#filter-by-metadata)).

## Before you upgrade the server

- **Retention moved to the web app.** The upgrade copies each project's `storage.garbage` to **Admin → Retention**, and *qaboard.yaml* no longer counts. Look at these settings before the next cleanup ([how long results are kept](https://samsung.github.io/qaboard/docs/storage/deleting-old-data#retention)).
- **Git clones are off by default.** Turn on `git.clones` if projects list `project.milestones` in *qaboard.yaml* (cleanups skip them otherwise), or restore artifacts from source ([clones](https://samsung.github.io/qaboard/docs/backend-admin/git-hosts#clones)).
- **Restart PostgreSQL:** its `max_connections` goes from 250 to 320 (500 in the chart). *production.yml* now starts 8 uWSGI processes per replica: `QABOARD_UWSGI_PROCESSES` changes it ([sizing](https://samsung.github.io/qaboard/docs/backend-admin/deployment)).
- **Helm:** Redis now has a password. If you use your own `secret.existingSecret`, add it there ([Kubernetes](https://samsung.github.io/qaboard/docs/backend-admin/kubernetes#what-runs)).
- **Your own nginx configuration:** update it from `services/nginx/`, which has the fix for uploads. HTTPS clients now need TLS 1.2.
- **`UWSGI_UID`:** if you set it, rebuild the backend's image and keep the container's `SETUID` and `SETGID` capabilities.
- **Admin tokens:** acting on other people's runs, exports and collections now needs a token with the `admin` scope, or a browser session.

Migrations no longer block a server in use ([migrations](https://samsung.github.io/qaboard/docs/backend-admin/deployment#migrations-and-locks)).

## What's new

### For people looking at results
- **Commit pages open on what broke:** failed runs, missed targets and regressions first, each with why. Show runs as cards, a contact sheet, tiles or rows, and go through them with `j` and `k` ([commit page](https://samsung.github.io/qaboard/docs/user-guide/commit-page#order)).
- **Compare a run's log with its reference's**, without the noise of timestamps ([logs](https://samsung.github.io/qaboard/docs/user-guide/logs#compare-logs)).
- **New viewers:** robotics recordings (MCAP, Rerun's *.rrd*), 3D volumes like medical scans, and richer point clouds (PLY, LAS, colors, distance to the ground truth) ([viewers](https://samsung.github.io/qaboard/docs/viewers)).
- **Compare images and videos with any file,** like the run's input or its ground truth ([image viewer](https://samsung.github.io/qaboard/docs/user-guide/image-viewer#compare-with-another-file-of-the-run)).
- **Find inputs by what they show,** where admins set up smart search ([smart search](https://samsung.github.io/qaboard/docs/user-guide/inputs-and-collections#smart-search)).
- **On a phone,** pages, run cards and dialogs fit the screen. Everywhere, pages open faster.

### For projects and scripts
- **More test reports:** `qa upload` reads `go test -json`, .NET TRX, CTRF, TAP and Allure, next to JUnit XML ([upload results](https://samsung.github.io/qaboard/docs/upload-results)).
- **Inputs in a bucket** (experimental): `inputs.database: s3://bucket/folder` ([inputs in buckets](https://samsung.github.io/qaboard/docs/inputs-in-buckets)).
- **A commit's artifacts from Python** (experimental): `qaboard.artifacts("group/repo", commit="main").local_path("models/net.onnx")` ([artifacts in scripts](https://samsung.github.io/qaboard/docs/storage/artifacts#scripts)).
- **`qa api`** calls any endpoint of the server as you, like `gh api`, and `qa get --json` prints settings as JSON ([HTTP API](https://samsung.github.io/qaboard/docs/http-api#administration)).
- **Secrets for webhooks and Jenkins builds:** *qaboard.yaml* names them, and the server keeps their values ([secrets](https://samsung.github.io/qaboard/docs/triggering-third-party-tools#secrets)).
- **`qa init` needs no shared disk:** new projects send their files to the server.
- **Faster `qa`:** batches of hundreds of runs start sooner, and commands no longer wait for the update check without network.

## Other fixes
- Deleting a run, by hand or in a cleanup, could delete other runs' files in the same folder, even a milestone's. They're now kept.
- Upgrading `qaboard` while runs are in progress no longer fails them.
- What a run couldn't send, even one killed halfway, is kept for `qa sync`, which no longer replaces a newer attempt.
- Runs stopped by `bkill` or Kubernetes no longer stay *running*.
- On machines with several GPU models, runs show the GPUs they use.
- Security: `qa gate` no longer sends its GitLab token to another host when it's redirected. If your GitLab moved, set `GITLAB_HOST`.

The full list, web app and administration included, is in the [release notes](https://samsung.github.io/qaboard/release-notes) and the [commits since 2.0.0](https://github.com/Samsung/qaboard/compare/v2.0.0...v2.1.0).
