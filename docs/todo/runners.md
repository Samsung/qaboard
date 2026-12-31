# To do: agents, runners and system metrics

What each section means: [README.md](README.md).

Design and follow-ups of the Kubernetes runner: [docs/design/kubernetes-runner.md](../design/kubernetes-runner.md). Security
boundaries are documented for admins in `website/docs/backend-admin/runners.mdx`: we rely on the cluster's own tools
(namespaces, Pod Security, admission policies, Kueue/ResourceQuota) rather than re-implementing them.

## To fix

### Kubernetes
- Secrets aren't forwarded to pods (they'd be stored in ConfigMaps), except the token of a batch QA-Board started
  (`is_batch_token`, `qaboard/runners/env.py`): runs of a `qa batch` from CI or a terminal that send results to a
  server that requires a token need a Secret through `job_template` (`env.valueFrom.secretKeyRef`) or a shared HOME
  after `qa auth login`. An `env_from_secret` option would be simpler. [S, API]

### Dask on other schedulers
- The Dask scheduler is unauthenticated, and the tasks it holds carry the runs' environment, secrets included: the
  docs give a NetworkPolicy, which only helps on clusters that enforce them, and not between users of a namespace.
  Real fix: distributed's TLS security (a certificate per batch, in a Secret the pods mount). [M, behaviour]

### Celery and runs on the server
- On a server with `ingest.auth: token`, the web app can't start or redo batches through LSF (the bridge, or `bsub`
  from the server): their jobs don't get the server's environment, so no batch token (`tokens.RUNNERS_WITHOUT_TOKEN`),
  and `artifacts.runner_unsupported` refuses them up front, even when a shared HOME holds a `qa auth login`. The other
  runners get the batch's token (`tokens.mint_for_batch`): passing it through the bridge would lift this. [S, API]

### qa doctor
- No server version compatibility check (the server doesn't expose its version). It reads `QA_BATCH_LSF_QUEUE` and the
  like, but has no options for them (`qa batch --lsf-queue`), and doesn't read the batches' own runner settings. [S, behaviour]

## To decide

### Kubernetes
- **A namespace is a trust domain** for batches started from the web app: the driver pod runs the project's code with
  a ServiceAccount that can create Jobs, so users who start batches in a namespace can act as each other (documented;
  `QABOARD_KUBERNETES_RUN_AS=<uid>:<gid>` runs them all as one account). Real per-user isolation: the backend creates
  the run Jobs itself, the driver calls back with a per-batch credential (design doc, "Follow-ups"). [L, API]

### Celery and runs on the server
- Tasks and their results are pickles (`qaboard/runners/celeryconfig.py`). For workers it changes nothing: a task is a
  command to run, so whoever writes to the broker runs code there anyway. But `qa batch` also unpickles the results it
  reads, on the machine that started it. Keep the broker on a trusted network, with a password (it's opt-in, and not
  published outside the host by default). JSON would need new messages (tasks carry a `Job`), and a release where
  workers read both before clients send the new ones, then one that refuses pickles: `qa`, the server and the workers
  aren't upgraded together, and other apps send tasks to the same workers. `ssh_task` (`api/tasks.py`) is JSON
  already. [M, compatibility]
- Listing a batch's tests in the form (`POST /api/v1/tests/group`) runs `qa batch --list` with the project's code
  when its entrypoint defines `iter_inputs`: only with `local`/`celery`, in the scrubbed environment, synchronously in
  the request (240 s at most). With other runners the form can't count the runs (`unlisted`): it could ask the runner
  (a Kubernetes pod) instead. [M, behaviour]

### System metrics
- **System metrics, next** (`qaboard/system_metrics.py`, docs `website/docs/system-metrics.mdx`):
  - **PSS** next to the RSS sum: forked workers (PyTorch DataLoader) count their shared pages once each in the sum.
    `memory_full_info().pss` reads smaps: measure its cost on a big process before sampling it every 5 s.
  - **More from GPUs**, one number each in the summary: energy (`nvmlDeviceGetTotalEnergyConsumption`), throttle
    reasons, XID/ECC errors. DCGM's `SM_ACTIVE`/`PIPE_TENSOR_ACTIVE` where DCGM runs: what "busy" really means.
  - **Disk I/O** of the process tree (`io_counters`, read/written bytes): shows trainings waiting on their data.
  - **MIG instances**: today they fall back to the GPUs the run's processes use, with the whole GPU's numbers.
    Their own memory needs `nvmlDeviceGetMigDeviceHandleByIndex`.
- **Heartbeats rewrite `outputs.data`** every 2 minutes for each running run (`report_output_progress`), as they carry
  `resources`. "Skip the write when nothing changed" doesn't help: `resources` changes at each sample (times, averages,
  CPU time). Either write only when the peaks change, and killed runs show older averages, or keep `resources` in a column
  of its own. Measure first whether the database notices. [M]

## To check

### All runners
- Real: the Kubernetes runner on a kind cluster (`.github/scripts/kubernetes_runner_e2e.py`, CI job
  `kubernetes-runner-e2e`), Dask with `cluster.type: local`, a real Celery worker for stopping batches
  (`tests/test_celery_stop.py`), backend integration tests on Postgres for stop/tuning/redo. The server starting and
  stopping batches on kind, installed with the Helm chart, for a project without a shared storage
  (`.github/scripts/helm_e2e.py --kubernetes`, CI job `helm-e2e`).
- Dask's workers on small real clusters of Slurm, OpenPBS, Grid Engine, HTCondor and OAR, in containers, with the real
  server: `tests/realworld/schedulers/` (by hand, not in CI; what we learnt: its `FACTS.md`). Not there: cgroup v2, a real GPU, other versions
  or forks (Torque, Open Cluster Scheduler), accounting, preemption.
- Only with fakes/mocks: LSF and Moab commands (submit, cancel; they need a license), Jenkins, Dask on
  Kubernetes (`KubeCluster`), the server starting batches on a cluster with a shared storage. Try them on a real cluster before
  advertising them. `run_as: user` with a non-root UID first runs for real in CI. [M, no change]

### Site runners
- The windows runner's PowerShell (`powershell_line`) was run with PowerShell 7 on Linux only, in its "legacy" way of
  passing programs' arguments, which the script sets to match Windows PowerShell 5.1: never on a Windows host, through
  Jenkins, nor with 5.1 itself. It refuses commands with `||`, pipes, redirections or `$`: runs' commands have none,
  callers with their own PowerShell set `powershell` on the run context. [S, no change]

### System metrics
- Slurm's cgroups were read on a real cgroup v1 node (job's limit, usage and kills), not with cgroup v2. LSF's, Kubernetes
  pods', NVML and nvidia-smi only through fakes in `tests/test_system_metrics.py`: check a GPU job and an LSF job with
  cgroups. The runs of Dask workers don't show their job's cgroup, which counts their neighbors: with several `runs_per_pod`
  on Kubernetes, and Celery workers in pods, they still do. [S, behaviour]
- The process tree is found again at each sample (`psutil` `children(recursive=True)`, which reads every process of
  the machine): on hosts with thousands of processes, measure its cost. [S, no change]

## Waiting

### Site runners
- `qaboard/runners/jenkins_windows.py` is a shim for the code that still imports the windows runner from `qaboard`
  (`qaboard.runners.jenkins_windows`, and `from qaboard.runners import JenkinsWindowsRunner` through the package's
  `__getattr__`): it is the site package's module (`qaboard_site_sirc.jenkins_windows`), or an ImportError that says where it went.
  Remove it once SIRC's scripts import the site package. [S, API]

## Known limits

### Agents and CI jobs
- **Agents** (`qa agent run`, steps 1 of `docs/design/batch-agents.md`): the web app's Run Tests form starts their
  batches with batch names people type (the server has neither the commit's batch files nor its inputs: no list of
  batches, no count of tests, and a typo is only found by the agent, whose refusal is in the request, not on the
  form); "Start from a previous batch" and "Run again" may offer batches kept in QA-Board that agents refuse;
  an agent runs `--jobs` requests at a time (4) as one account on one machine, with nothing between them but their
  folders; batches kept in QA-Board run on agents unless `--commit-batches-only` (no allowlist of their keys: a batch chooses
  its runner and its database); the form lists them for agents but not the commit's own (typed), and doesn't let
  people edit them there; the commit's artifacts are added to the agent's working copy from the server (also from
  a storage it shares: `?shared=1`, where a manifest without SHA-256 makes the server hash every file at each
  listing), never over tracked files, without removing files a later save dropped, and a failed fetch only shows in
  the batch's log; redo trusts the server for which inputs (under the commit's `inputs.database`, `--databases`) and
  doesn't know batches' own databases; a request given back by every agent that is online fails, even if another one
  starts later; a commit the agent already has on an allowed branch isn't fetched again, so a branch rewritten on
  the remote is seen at the next fetch; batches on a commit share its working copy (`builds/`, built once): two that write the same files there at once
  aren't kept apart, a build that depends on the first requester's environment is everyone's, and a commit's
  working copy keeps its runs' files until it is evicted (`--keep-builds`); claims scan every service token (`agent_tokens`); an automated tuning's search (its journal) is sent to the server
  with the agent's reports (`batch_requests.journal`, at most 2 MB: a bigger one stays on its agent, and is lost to
  the others) and its copies in `<workdir>/optimize/` are never removed; two requests of the same tuning at once
  write the same journal; stopping a batch ends its request, and the agent interrupts `qa batch` at its next report
  (10 s): runs that a scheduler already started only stop if `qa batch` stops them on Ctrl+C; the driver's log is the
  end of its output (64 KB, `batch_requests.log`, sent with each report), not the whole file; the tuning form doesn't list a batch's inputs. The Access page lists a project's agents (`webapp/src/access/Agents.jsx`), not a folder's or the server's. Agents are found by scanning service accounts'
  tokens (fine for tens). Folders' agents are created with the API. Windows wasn't tried. On servers that run batches too, a batch sent to an agent (`run_on`) can't use the CI workflow by name, and "Start from a previous batch" doesn't remember who ran it. `--run-as-command` was tried with a stand-in command only, never with sudo or a scheduler's bridge: the working copy's permissions for other users, `agent.setup` running as the agent, and stopping a batch that runs as someone else (signals) are untested. [M]
- **Batches run by a CI job** (`backend/agent_dispatch.py`): GitHub Actions and GitLab CI (no Jenkins); a GitLab trigger token is only checked by the first batch;
  each job takes the batch that waits for the longest, not the one it was started for: when a job fails before asking, the last batch waits for the next one;
  a folder's workflow is set with the API (the Access page sets a project's); one job per batch, started only when no agent is online, even when the
  one online can't take the project's repository or is busy for hours; we don't follow the job (its run isn't
  linked from the batch: GitHub's dispatch doesn't say which run it started), so a job that fails before asking
  shows as "waiting" until the request expires (`agents.wait_minutes`); the project's GitHub token isn't checked again after it is
  saved (expired tokens are found at the next batch). GitLab CI is tried on a real GitLab (`tests/realworld/gitlab`, by hand), GitHub Actions against a fake only. [M]

### Kubernetes
- Without a shared filesystem, `qa batch` needs an image per commit (`{commit}` in `image`, with `workdir`) and
  `storage: upload`; inputs still come from mounts or the user's code. Batches started from the web app still need
  a shared storage, or the artifacts `qa save-artifacts` sent: the pods download them, once per pod. Images per commit are looked up in their registry with pull
  secrets or `docker login` only (no credential helpers, no cloud IAM: ECR/GCR/ACR without a pull secret read as
  "can't tell"), once, without waiting for a CI that is still pushing; `--prefix-outputs-path` isn't mapped to
  `workdir`. [M, API]
- *run-N.sh* forwards SIGTERM to the run through the script's process group, which it leads as the pod's PID 1:
  run by hand from a process that doesn't make it a group leader, only `timeout`'s runs get the signal, and
  the script waits for the others until SIGKILL. A command that ends in the background (`qa run ... &`) isn't
  waited for. [S, behaviour]
- One namespace and kubeconfig context per batch: runs whose input type sets another one get a warning and use the
  batch's. When a group needs several Jobs (different pod specs, or too many runs for one ConfigMap), `concurrency`
  applies to each Job (with a warning). [M, behaviour]
- Kubernetes ≥ 1.29 only (per-index retries, `backoffLimitPerIndex`): older clusters are refused, by `qa doctor` and
  when a Job loses the field. [S, no change]
- Image pulls that keep failing for a pod fail the batch after 5 minutes, unless pods of its Job run or ran (a node's
  problem); waiting in a Kueue queue is never fatal. A fatal problem deletes all the batch's Jobs, also the groups
  whose pods run fine: the batch fails as a whole, like with Ctrl-C. [S, behaviour]
- The per-run `timeout` needs GNU coreutils' `timeout` in the image (BusyBox's is refused: it signals only its child):
  no portable fallback (killing `qa run` and what it started needs a process group). `qa doctor --test-job` checks
  it, and runs fail saying so. [S, behaviour]
- Why pods are pending is in the runs' `log.pending.txt` (and `log.pending.txt` next to a detached job's `log.txt`).
  When the pods run as another user than `qa batch`, it only writes there if the output directory exists (creating it
  would make it ours). A note written just as the pod starts can stay behind (the pod deletes the file when it
  starts). The server shows a driver's note only for a day after it's submitted: it doesn't follow drivers, whose
  submissions stay "submitted". [S, behaviour]
- The server only stops batches in namespaces listed in `QABOARD_KUBERNETES_NAMESPACES` (otherwise a warning), and the
  pending driver pod is only watched for 20s after it's submitted. When the driver fails to start in those 20s, the
  server deletes only its Job (`qaboard.io/role=driver`), like after: run Jobs its `qa batch` may have created keep
  running until the batch is stopped. [S, behaviour]

### Dask on other schedulers
- `--no-wait` and server-side stops on Slurm/PBS/SGE/HTCondor/OAR/Moab need those commands where the driver or the
  server runs; the backend image doesn't ship them. Old Torque truncates job names over 15 characters; Moab is assumed
  to run on Torque/PBS. [M, no change]
- Worker jobs that end are replaced (`qaboard/runners/worker_jobs.py`), also those someone cancels by hand: stop
  `qa batch` or its driver's job instead, then they all go. Runs start again from the beginning, at most 4 times
  (Dask's `allowed-failures`), with what shared the worker job of a run that used too much memory. [S, behaviour]
- Batches stopped from the web app of a server from before August 2027: it doesn't tell a `qa batch` that waits in a terminal, which
  replaces the worker jobs the server cancelled. Its runs still stop. Upgrade the server first. [S, no change]
- When the `--no-wait` driver's job is killed at once (its node dies, or it is cancelled while it waits), nobody tells
  QA-Board: the runs that didn't start stay "pending". When it gets a SIGTERM (`scancel`, its time limit), it says so. [M, behaviour]
- A run that was starting when its batch is stopped from the web app can say it runs just after, and be killed: it shows as
  running until it was silent for 15 minutes. Seen on OAR, whose `oardel` returns before the jobs end. The server knows
  which commands it stopped (`batch.data.stopped_commands`): it could refuse those starts. [S, behaviour]
- On LSF and Moab, worker jobs that end before their worker connects aren't found (`LIST_COMMANDS`), and LSF's workers
  keep Dask's nanny: not tried on real ones. [S, no change]
- OAR: dask-jobqueue's 30-minute walltime stays unless `walltime` is set (`qa doctor` warns). [S, behaviour]
- On PBS, Grid Engine, HTCondor, OAR and Moab, the `--no-wait` driver reads its environment in the home folder
  (`write_driver_env`): where nodes have another one, it only gets its paths and `QABOARD_*`/`QA_*`, without the token. A driver
  that never starts leaves the file for 30 days. [S, behaviour]
- Dask on Kubernetes needs the Dask operator; `KubeCluster` can't pick a kubeconfig context (only the current one);
  the scheduler pod asks for 1 CPU and 2Gi. [S, behaviour]

### Celery and runs on the server
- From the server, stopping Celery batches only reaches the server's broker (`CELERY_BROKER_URL`): batches sent to a
  team's own broker or vhost keep running (broker URLs from batch data can't be trusted). [M, behaviour]
- Workers remember revoked tasks in memory: a worker started after a stop may still run the batch's queued tasks,
  unless workers use `--statedb`. Terminating running tasks needs Celery 5.3+ and the prefork pool. [S, behaviour]
- `qa batch` started by the server with `QABOARD_TUNING_RUNNER=local`/`celery` (opt-in since November 2026) runs as a
  detached process of the backend container: another replica can't stop it, and redeploying the backend kills it.
  Tuning with `lsf` and no bridge still runs `bsub` from the server's container. The web app says before people
  click when nothing would run a batch or a redo (`webapp/src/batches/batchSituation.js`), except: on servers that run
  batches with LSF and no bridge, redo is grayed out even for runs an agent ran, which an agent would redo (the web
  app doesn't know who ran them); and a batch of a project whose agents are all offline is refused rather than queued
  for when one starts, even when the project lets its batches wait for days (`agents.wait_minutes`). [M, behaviour]
- The backend restores artifacts with `qa save-artifacts` in a git worktree of the commit (`CiCommit.save_artifacts`,
  "Restore the artifacts"), with the server's full environment: it runs QA-Board's `qa` on the repository's
  *qaboard.yaml*, not the project's code. [S, no change]

### LSF
- A bridge template that leaves `{bsub_command}` unquoted after `ssh` (`ssh host {bsub_command}`) has its bsub
  options parsed twice, here and on the bridge host: a path with a space in `-o`/`-cwd` breaks (the job's script, a
  here-document, reaches ssh's stdin unchanged). Templates that put it in quotes get it escaped (`fill_bridge` in
  `qaboard/runners/lsf.py`). [S, docs]
- SIRC's `bsub_su` wrapper isn't in the repo (`sirc/runbooks/lsf-bridge.md`, in its site repository). The bridge path's
  environment isn't scrubbed like local dispatches. [S, no change]

### Site runners
- The server stops and starts runs only with QA-Board's runners: a site runner's batches can't be stopped or redone
  from the web app (`runner_jobs.STOPPABLE_RUNNERS`, `redo._is_runner`), and say so as a warning. [M, no change]

### System metrics
- `CUDA_VISIBLE_DEVICES` indexes are matched to NVML's indexes: CUDA counts the fastest GPU first unless
  `CUDA_DEVICE_ORDER=PCI_BUS_ID`. On machines with several GPU models we show the GPUs the run's processes use, but in
  a container we don't see their pids: the run can still be shown another GPU there. [S, behaviour]
- Older `qa` don't ignore *system.series.json* in bit-accuracy checks: mixed versions see differences. [S, no change]
