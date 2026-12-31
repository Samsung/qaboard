# Batches on the project's own machines: `qa agent`

Status: accepted (2026-12). Steps 1, Stop (of 2), `qa optimize` (of 3) and 4 on GitHub are built (`backend/backend/agents.py`, `qaboard/agent.py`; what it leaves out:
`docs/todo/runners.md`); the next steps are not. A first draft was reviewed against the code and narrowed ("What the first
draft got wrong"); the review's decisions are in: agents serve a prefix of projects, protected branches by default.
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
compute; a runner serves a declared set of projects; each job gets its own short credential. Their known weak point
is **who chooses the code and the commands a runner executes** (pull requests from forks on self-hosted runners).

## Proposal
**`qa agent`: a process the project's team starts on a machine that can run their batches. It asks QA-Board which
batches people requested, and runs `qa batch` for them from its own checkout of the repository.** The server keeps
the requests; it never connects to the agent.

```
web app / qa batch --commit ──► POST /commit/<sha>/batch ──► the batch's submission: "waiting for an agent"
                                                                   ▲ asks every few seconds (HTTPS)
team's machine:  qa agent ─────────────────────────────────────────┘
                   └─ git fetch, checkout <sha> ─ qa batch --label … ─► runs send their results and files
```

### The rule: the agent trusts its checkout, not the server
An agent runs code with what its machine can reach. Everything that decides *what runs and how* comes from the
commit, in the agent's own clone:

| From the agent's checkout of the commit | From the server's request |
|---|---|
| the code, qaboard.yaml, the batch files, the runner and its options (queue, image, mounts, run-as), `.envrc`, the database of inputs | the commit id, the batch names, the label, the platform, the tuning values, whether existing runs are redone |

- The agent builds the `qa batch` command itself. Tuning values are passed as data (`--tuning-search`), never
  through a shell. They reach the project's code as parameters, like anyone's `qa batch --tuning`.
- **Batches are read from the commit's batch files only.** Batch files kept in QA-Board (shared, private) or sent
  with the request are not used by agents: a batch chooses its runner and its options (`qaboard/iterators.py`), and
  LSF options end up in a shell command (`runners/lsf.py`), so whoever writes a batch file runs commands on the
  agent. Later: accept them with the allowlist that redo already has (`redo.SAFE_JOB_OPTIONS`), without runner
  keys or absolute databases.
- **Artifacts** (since: the agent adds the commit's saved artifacts to its checkout, around tracked files, now that
  artifacts belong to their sender, `--artifacts trusted` for the project's own only). At first: no artifacts from
  the server. `qa save-artifacts` lets any token that sends results replace a
  commit's files (`api/commit_artifacts.py`): they don't prove what the commit's code is. The agent builds from its
  checkout: `agent.setup` in qaboard.yaml (a command, e.g. `make`), from the commit like the rest.
- **Which repositories**: the agent's own list, where it runs: `qa agent run --repos 'github.com/acme/*'`. A project
  whose repository (qaboard.yaml's `project.url`, in the commit) isn't one of them is refused: an agent runs code
  committed to its organization's repositories, whatever projects exist on the server.
- **Which commits**: protected branches by default: the repository's default branch, and `--refs 'release/*'` for
  more. After `git fetch`, a commit that isn't on those refs *in the agent's clone* is refused. `--all-branches`
  opts in to every commit the repository's remote has: for teams where whoever pushes a branch may already run it
  there, as with their CI. Its help and the docs say what it means: anyone who can push a branch (and on GitHub,
  open a pull request from a fork: `refs/pull/*` are never fetched) chooses what runs on the agent's machine.
  The server's idea of protected branches isn't used: it comes from what clients sent.

So a developer, or a compromised server, can make an agent run: an allowed commit of an allowed repository, with the
batches that commit defines, and chosen tuning values. Not other code, other commands, another runner or image.
It is the surface of a CI's self-hosted runner, and the same advice holds: the agent's machine should only reach
what batches need.

### Agents
- **Who**: an agent serves **a prefix of projects**: a namespace (`acme/*`), a folder (`acme/camera/*`) or one
  project, sub-projects included. One agent for a team's projects, owned by whoever runs their infrastructure, and
  projects created later under the prefix are served without touching it. It is a *service account* (they exist:
  Admin → Service accounts) with a token **restricted to the agent endpoints** (a new scope, `agent`, refused
  everywhere else like the tokens for images are in `actor.resolve_actor`) and to that prefix (tokens' project
  patterns: `tokens.matches_project`). Created by the prefix's owners (the owner role on the namespace or folder),
  or admins. Its account must be a developer where it runs batches (`agents.AGENT_PERMISSION`, `runs.ingest`): they
  send results as the people who start them (migration 9d1e4c7a2b35 made the agents set up as viewers developers). An organization of several namespaces, when QA-Board has them, is a longer list of prefixes.
- Anyone can create a project under a prefix they may write to: what protects the agent is its own lists of
  repositories and refs, not which projects exist.
- `qa agent run`: asks `POST /api/v1/agents/requests` every few seconds (a short, indexed query: no long poll, the
  default server has 8 request threads), says it is alive, runs **one request at a time**.
- **Isolation is the team's**: the doc and `qa agent run` say to run it as a dedicated account or in a container
  that only reaches what batches need. The project's code runs as the agent's account: it can read the agent's
  token. That token only serves requests of its projects, so what leaks is "run allowed commits there", which
  developers have anyway. The agent gives the driver an explicit environment (the batch's token, not its own).
- On servers that start no batches themselves (`QABOARD_TUNING_RUNNER` unset), a project's agents run all its
  batches. On servers that do, agents run the batches that ask (`run_on: agent`, or `agent:<name>` for one agent:
  another site's cluster), chosen per batch in the form and with `qa batch --commit --run-on`; the default stays
  the server's runner (`agents.wanted`).
- **Run as who started the batch** (`--run-as-command 'sudo -n -E -u {user}'`, `--run-as-users`): the agent's own
  command and its own list of users; the name is the server's (validated as an account name, never root, one
  argument). It moves the agent from "runs allowed commits as one account" to "runs them as any allowed user the
  server names": said in the docs.

### A request's life
The request is the batch's *submission*, as today (`record_submission` on `Batch.data`: status, logs, what the form
had), plus a small table to claim them (`command_id`, project, status, agent, lease).

`waiting` → `claimed` → `running` → `done` / `failed` / `stopped`, or `expired`.
- **Claim**: one agent gets it (`SELECT … FOR UPDATE SKIP LOCKED`), once: a claimed request is never given again.
  Reports are accepted from that agent, for that claim.
- **The batch's token is minted at the claim**, for the requester (`tokens.mint_for_batch`, always for agents), after
  checking again that they still have the role and that the token they asked with still works. It should read only
  its commit, not the whole project, as it does today (`docs/todo/runners.md`).
- **Files**: runs send theirs (`QA_STORAGE=upload`, or the project's bucket): the agent's disk isn't the server's.
- **Stop**: the agent learns it when it asks or reports, and stops the batch's jobs with its command id (the
  runners' `JobGroup`), since `qa batch` returns once runs are submitted.
- **Silent agent**: after 5 minutes without a word, the request fails and its token is revoked.
- **Expired**: when no agent that could take it was seen for `agents.wait_minutes` (15 by default; a project's owners
  set theirs), not after that long in the queue behind a busy agent. The jobs worker looks, since no agent may be left to
  ask, and an agent that comes back expires what waited too long before it takes anything. Who started it gets an email.
- The CI's label (`default`) can't be used, so that an agent's runs don't replace the CI's on reference commits.
- At most a few waiting requests per person and project (`backend/limits.py`).
- Audited: the service account and its token, each claim (`batch.claim`, with the agent), on top of `batch.start`.

### What users see
- Projects with an agent seen recently get the buttons back: Run Tests, tuning, `qa batch --commit`.
- After starting: "Waiting for an agent" (which one), then the usual logs and runs.
- No agent seen recently: the form says so before submitting, with the command that starts one.
- The form offers the commit's batches. Batches saved in QA-Board are shown as not available with agents, and why.
- Refusals by the agent are shown as they are: "this commit isn't on main or release/*: the agent only runs those".

### Exports (December 2026)
`qa agent run --export-to NAME=FOLDER` also writes exports into folders of its machine
(`docs/no-shared-storage-audit.md` §3): its claims say `export_roots` (and `batches: false` without `--repos`); the
same `/api/v1/agents/claim` answers either a batch or `{kind: "export", token, root, folder}`. Exports never go to
agents that don't advertise the folder asked for (older agents never get them). The export's token is of who asked,
confined to that export's endpoints; the agent reports with its own token, like for batches. The agent decides where:
the folder is always a new one inside FOLDER, whatever names the server sends.

### Parameters for the tuning form (December 2026)
The form's suggestions come from the project's `params(context)` hook (`qaboard/params_contract.py`), which needs the
commit's code: `POST /api/v1/tests/params` asks an agent when an agent would run the batch. The claim answers
`{kind: "params", id, claim_id, token, batches, changes, batches_files?}`, only to agents that say `params: true`, and
before batches, in turns: someone is waiting, but new questions can't hold batches. The agent prepares the commit like for a batch (same checks, same build), runs
`qa batch --list-params --list-inputs`, and reports its answer. It reads the entrypoint first: without a hook, it builds nothing.

Questions live in Redis, not in the claim table (`backend/backend/params_agents.py`): nobody needs one once the form is
closed, and the answer is a cache entry (`params_answers.py`). The form asks again every few seconds (`202`), which keeps
the question alive; no request waits for an agent. The token of a question is of who asked, reads only, and is deleted
a day after it ends. `--once` agents don't take questions: their CI job was started for a batch.

### Listing the tests before running (the tuning form)
The form lists the inputs a batch would run on. Without the project's code and its inputs on the server, only
collections resolve there. First: the form shows the batches' names and what their files say, and the inputs once
runs start. Later: a `list` request that an agent answers, like the parameters above.

## What the first draft got wrong
Checked against the code:
- **"The agent receives data, not a script" wasn't enough**: the batch files' snapshot is data that picks the
  runner, LSF options (shell), the image, the database. Hence batches from the checkout only.
- **Server-side "protected commits" can't be trusted**: artifacts of a commit can be replaced by any ingest token,
  and the project's reference branch comes from what clients send. Hence the agent's own refs, and no artifacts.
- **"A server can't make it run foreign code" was false** with artifacts and snapshots served by the server.
- **A 30 s long poll holds a request thread**: 8 on the default deployment.
- **`mint_for_batch` returns no token** on servers with a shared storage and `ingest.auth` off, and needs a signed-in
  requester: a claim has none.
- **Stopping the driver stops nothing** once runs are submitted to LSF or Kubernetes.
- **The existing flow assumes the server's disk** (the batch's folder, the snapshot, `QA_OUTPUTS_COMMIT`, the
  optimizer's journal) and refuses requests without `QABOARD_TUNING_RUNNER`.

Two of these were holes of the other flows too: replaceable artifacts, and the project's configuration replaced by
any commit that claims the reference branch. Both are narrowed since (`backend/sender_trust.py`; what is left:
`docs/todo/security.md`).

## Alternatives considered
- **The server starts a CI job** (`workflow_dispatch`, a GitLab pipeline with variables) that runs `qa batch`. No
  agent to keep alive, the CI's own isolation, secrets and branch protections; but minutes of latency, a pipeline
  per click, and the server needs a token of the CI (`actions.ci_jobs`). The same requests could be served that
  way: second.
- **The server reaches in** (SSH, a Kubernetes API of the team): credentials of the team's compute on the server.
- **Webhooks to the team**: needs an inbound endpoint on their side.

## Plan
1. The claim table, the `agent` scope, the endpoints (requests, claim, report), `qa agent run`: one request at a
   time, `qa batch` only, the commit's batches, the agent's repositories and refs, `agent.setup`, runs that send
   their files. The form's states. Off unless a prefix has an agent, and only without `QABOARD_TUNING_RUNNER`.
2. Stop, the agents' page in a project's Admin, `qa doctor --agent`.
3. `qa optimize` (done: a long driver; the request carries the search's configuration as text, the agent writes it
   and keeps the journal in `<workdir>/optimize/<project, commit, label, platform>/`; the batch's token also covers
   the iterations' batches and ends with the driver; the journal is sent with reports and given to the next
   request of the same tuning, on any agent), several requests at a time (done: `--jobs`, threads in one account;
   each as its own account or container is not), redo (done: the runs as data, without their runner; the agent
   checks their databases against the commit's `inputs.database`), labels. An agent gives back what isn't its to
   run (`declined`): the request waits for the project's other agents.
4. CI dispatch: the same requests served by a CI job the server starts (`workflow_dispatch`, a GitLab pipeline)
   that runs `qa agent run --once`: the CI's isolation and branch protections, and free minutes for public
   repositories. Sweeps from the web app on a project with nothing but its CI.
   Done for GitHub Actions and GitLab CI (a pipeline trigger token, one variable `QABOARD_AGENT=1`) (`backend/agent_dispatch.py`): the workflow is set on the server by the project's (or a
   folder's) owners, not read from qaboard.yaml (the project's configuration follows whoever claims the reference
   branch: `docs/todo/runners.md`), with a token of theirs (encrypted) or the server's own (`actions.ci_jobs`). It is
   started only when no agent is online, without inputs: the job claims like any agent, so the CI learns nothing
   from us and the agent's rules (repositories, refs) still decide what runs. Requests only go to github.com or a
   GitHub host the admins configured.
5. Batches kept in QA-Board: done as an opt-in of the agent (`--server-batches`, the files come as data and are read
   after the commit's own), without an allowlist of their keys: who runs the agent decides that the project's
   developers are trusted with its machine. The `list` request: not done.
6. One working copy per commit (`builds/<clone>-<commit>`), built once, shared by its batches, evicted least recently
   used: a sweep builds once, and the paths runs record stay true while it is kept.

## Open questions
- **Projects that need what CI builds** (binaries not built by `agent.setup`): artifacts would need to be trusted:
  sent with a CI token whose verified `ref` is one of the agent's refs (`ci_trust.py` verifies it), and immutable.
  Not in the first steps.
- **Losing QA-Board's shared batches** in step 1 hurts teams that keep theirs there. How common is it outside SIRC?
- **Windows**: `qa agent` must run there for some projects. Check the local runner on Windows before promising it.
