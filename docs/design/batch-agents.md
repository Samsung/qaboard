# Batches on the project's own machines: `qa agent`

Status: proposal (2026-12), for review. Nothing here is built.
Related: `kubernetes-runner.md` (batches the server starts, its trust model), `ingest-upload-sdk.md` (runs that send
their files), `bring-your-own-bucket.md`.

## The problem
The web app starts batches (Run Tests, tuning, `qa optimize`, redo) and `qa batch --commit` asks the server to.
Today the server must reach where they run: its own container (`local`, `celery`), LSF, or a Kubernetes cluster
(`QABOARD_TUNING_RUNNER`, `backend/server_runner.py`). That fits a server installed next to the compute.

It doesn't fit a server that is not next to it:
- a team whose compute is behind its firewall, or in another cloud account, while QA-Board runs elsewhere;
- a server shared by teams that each bring their compute: admins won't give one team's batches the server's cluster,
  and the server must not run anyone's code (`actions.*`, `QABOARD_TUNING_RUNNER` unset).

There, the buttons that start batches say "start it from CI or a terminal with `qa batch`". The product loses its
loop: look at results, change a parameter, run again.

## How others do it
CI vendors solved this with **runners that the customer starts, which ask for work**:

| | Who connects | What a runner is | A job's credentials |
|---|---|---|---|
| GitHub Actions self-hosted runners | the runner, long-polling HTTPS | registered to a repo, org or enterprise with a short-lived registration token; labels; groups that say which repos may use it | a token per job, for that repo, expires with the job |
| GitLab Runner | the runner, polling `POST /jobs/request` | an authentication token per runner; tags; protected runners only take protected branches' jobs | `CI_JOB_TOKEN`, per job |
| Buildkite agents | the agent, polling | a token per cluster/queue; tags | a job token; pipeline signing so agents refuse steps the server altered |

What they share: only outbound connections from the customer's side; the server never has credentials to the
compute; a runner serves a declared set of projects; each job gets its own short credential; and the known weak
point is **who chooses the code a runner executes** (pull requests from forks on self-hosted runners).

## Proposal
**`qa agent`: a process the project's team starts on a machine that can run their batches. It asks QA-Board for the
batches people requested, and runs `qa batch` for them, with the runner the project's qaboard.yaml chooses** (local,
LSF, Slurm through dask, Kubernetes...). The server keeps a queue; it never connects to the agent.

```
web app / qa batch --commit ──► POST /commit/<sha>/batch ──► batch request (queued)
                                                                   ▲ claim (long poll, HTTPS)
team's machine:  qa agent ─────────────────────────────────────────┘
                   └─ qa fetch-artifacts (or a checkout) ─ qa batch --label … ─► runs send results as usual
```

### What exists already, and is reused
- The request: `start_tuning` (`api/tuning.py`) checks it, snapshots the batch files, records a *submission* on the
  batch (`record_submission`: status, logs folder, what the form had) and audits `batch.start`.
- A batch's token: `tokens.mint_for_batch`, the requester's, limited to that commit and batch label, revoked when
  the batch stops or ends.
- A commit's artifacts without a shared storage: `qa save-artifacts` / `qa fetch-artifacts`.
- Runs that send their files (`storage: upload`, buckets), heartbeats, stopping a batch (`Batch.stop`).
- The driver's log sent over HTTP (`PUT .../submissions/<id>/log`), made for Kubernetes pods without storage.

An agent is one more value of "where the driver runs", next to `local`, `lsf` and `kubernetes`: `agent`.

### Agents
- **Registered by a project's or a namespace's owners** (Project → Admin → Agents, or `qa agent register`): a name,
  the projects it serves (one project, or a namespace's), labels (`gpu`, `windows`), and a token shown once. The
  token is a new kind (`qab_agent_…`): it only claims requests of its projects, reports on those it claimed, and
  reads nothing else. Owners revoke it.
- `qa agent run` (a service, a CI job that stays up, a pod): polls `POST /api/v1/agents/claim` (long poll, 30 s),
  says it is alive, runs at most `--jobs N` requests at a time, each in its own working copy.
- The web app lists a project's agents with when they were last seen, what they run, their `qa` version.
- No agent of the server's admins is special: a server's own compute stays `QABOARD_TUNING_RUNNER`.

### A request's life
`queued` → `claimed` (an agent took it: the batch token is minted now, for the claim) → `running` (the driver
started) → `done` / `failed` / `stopped`; or `expired` when no agent took it in time (default 15 minutes: the
person is told why, and what to start).

- **Which agent**: any agent of the project (or its namespace) whose labels cover the request's (`platform`, and
  labels the project's qaboard.yaml asks for). First come, first served.
- **What the agent receives is data, not a script**: commit, project, batch label, batch names, the batch files'
  snapshot, tuning search, platform, action on existing runs. It builds the `qa batch` command itself. Today's
  runners get a bash script the server wrote (`_generate_batch_script`): an agent must not run what a server (or
  whoever compromised it) types.
- **The code**: `qa fetch-artifacts` when the commit's artifacts were sent to the server; else a checkout of the
  commit in the agent's clone of the repository (it fetches; the commit must be reachable from the remote).
- **Stop**: the agent's poll and its heartbeats carry the ids to stop; it stops the driver like Ctrl+C
  (`qa batch` already stops its runs). A request whose agent is silent for 5 minutes is failed, like silent runs.
- **Logs**: the driver's log goes where Kubernetes drivers send theirs; the logs page needs no change.

### Who may make an agent run what
The weak point of every self-hosted runner. An agent runs the project's code at a commit, with whatever its machine
can reach.
- **Who**: starting a batch needs the developer role, as today (`runs.act`).
- **Which commits**, set per agent when it is registered:
  - `protected` (default): only commits of the project's protected branches and tags (`Project.protected_refs`:
    the reference branch and what qaboard.yaml lists, which already keep their results from being deleted): what
    GitLab's protected runners do;
  - `any`: any commit the server knows for the project. For teams where every developer may already run anything on
    that machine.
- **The agent checks too**: it refuses commits its clone can't fetch from the repository's remote, and with
  `protected`, commits not on those branches *according to its own clone*. A server can't make it run foreign code.
- **Secrets**: the agent passes the batch token only, like runners do (`qaboard/runners/env.py`); its own token
  never reaches runs.
- Audited: registration, revocation, each claim (`batch.claim`, with the agent), on top of `batch.start`.

### What users see
- Projects with an agent online get the buttons back: Run Tests, tuning, redo, `qa batch --commit`.
- After starting: "Waiting for an agent" (which ones could take it), then the usual logs and runs.
- No agent online: the form says so before submitting, with the command to start one. Never a batch that silently
  waits forever.
- Nothing changes for servers with `QABOARD_TUNING_RUNNER`: it wins unless the project chooses its agents
  (Project → Admin).

### Listing the tests before running (the tuning form)
The form lists the inputs a batch would run on. Today the server runs the project's code for that
(`run_with_timeout` in `api/tuning.py`, only with in-server runners) or reads batch files it has. Without the
project's code on the server:
1. batch files whose inputs are explicit, or collections: resolved by the server (as today);
2. globs and `iter_inputs`: asked to an agent (a `list` request, answered in seconds, cached per commit and batch
   files), else shown as "resolved when the batch runs".

## Alternatives considered
- **The server starts a CI job** (`workflow_dispatch`, a GitLab pipeline with variables) that runs `qa batch`. No
  agent to keep alive, the CI's own isolation and secrets; but minutes of latency, one pipeline per click, CI
  minutes, and the server needs a token of the CI (`actions.ci_jobs`). Worth offering next to agents, for teams
  that prefer it: the request and its states are the same, only who claims differs. Second.
- **The server reaches in** (SSH, a Kubernetes API of the team): credentials of the team's compute on the server.
  What this proposal avoids.
- **Webhooks to the team** (they receive, then run): needs an inbound endpoint on their side.

## Plan
1. `batch_requests` (queue, states, expiry), agents and their tokens, claim/heartbeat/report endpoints, `qa agent run`
   for `qa batch` (one request at a time), the form's "waiting for an agent". Behind a setting, off by default.
2. Stop, redo, `qa optimize` (a long driver: resumes from its journal when the agent restarts), `--jobs N`, labels.
3. The `list` request for the tuning form. Agents page in the project's Admin, `qa doctor --agent`.
4. CI dispatch as another way to serve requests.

## Open questions
- **Per project or per namespace first?** Proposed: both from the start (a namespace's agent serves its projects),
  one token kind.
- **`protected` as the default** makes the first try fail on a feature branch. Still proposed: the safe default,
  with the refusal saying how owners allow more.
- **Agents shared by a server's admins** for every project (a pool): same mechanism, registered by admins. Not in
  the first step: `QABOARD_TUNING_RUNNER` covers servers with their own compute.
- **Windows**: `qa agent` must run there (some projects' runs need it). Check `qa batch`'s local runner on Windows
  before promising it.
- **Where an agent keeps its working copies**, and their cleanup: one folder per request under `--workdir`, removed
  when the request ends (`qa fetch-artifacts`' cache keeps files by hash across requests).
