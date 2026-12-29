<!-- Add this section to the project's AGENTS.md or CLAUDE.md, with your batch names and metrics. -->

## Results with QA-Board
This project's results are tracked with QA-Board (https://samsung.github.io/qaboard/docs/). `qaboard.yaml` and
`qa/main.py` define what runs; `qa/batches.yaml` the batches.

- **Run the CI batch before claiming a change is better**: `qa --label <short-name> batch ci --json` (the JSON on
  stdout has the results' `url` and the `runs`), then read the results against the reference branch's:
  `qa gate --label <short-name> --reference-label default --json` for the verdict (the reference branch's CI
  results; `--reference-label "@<user>| default"` for your own `qa batch ci` on it, when CI didn't run there; outside
  CI the batch is saved as `@<user>| <short-name>`), or `qaboard.runs(<url>)` / `qa runs <url> --json` for each run's metrics.
  A median that moved is not enough: check the per-test changes and the failed runs.
- **Never loosen a gate rule, drop a test or change the reference to make `qa gate` pass**, and never post `/qa accept`: explain the
  regression, and a person decides.
- **On a pushed commit**, have QA-Board run the batch from the commit's artifacts, so local changes can't leak in:
  `qa --label <short-name> batch --commit <sha> ci` (prints the batch's page, returns at once; exit 2: try later),
  then `qa gate --label <short-name> --reference-label default --json` once the runs are done.
- **Metrics that matter here**: <!-- e.g. `map` (higher is better, target 0.15), `latency_ms` (lower is better) -->.
- **Never** edit or delete files under the results storage (<!-- e.g. /mnt/qaboard -->): runs' folders are shared.
- **Don't** add metrics or visualizations without declaring them (`Metric` or `define_metric`).
- Local-only runs: `qa --offline run --input <input>` keeps its files in `output/`; `qa --dryrun batch ci` lists what a batch would run.
