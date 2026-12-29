# QA-Board on a real GitLab

Does the pipeline people copy from the docs really stop a merge request that makes things worse? This starts GitLab (Community Edition) with a
runner, and QA-Board from this checkout, then does what a team does, with the files of `website/snippets/ci/` as they are.

```bash
./run.sh                 # all of it
./run.sh gate            # one story, or several
./run.sh --keep          # leaves GitLab, its runner and QA-Board up: look around, run again without the wait. Then --down
```

It prints a table of what passed, exits with 1 if something didn't, and cleans up. The stories (`stories.py`), each on GitLab projects of its own:

- **gate**: a regression fails the job, the status and the merge, with one comment; the next push updates it, and GitLab merges. `allow_failure`,
  `--allow-undecidable`, running the job again. Commits that skip the pipeline, or remove the gate from it.
- **merge-request-pipelines**: the same in pipelines of merge requests, with a test report (`--junit`). And a tag.
- **forks**: a stranger's merge request. **tokens**: which roles and scopes can post, and what `qa gate` says of the others.
- **bit-accuracy**: the docs' pipeline with `qa check-bit-accuracy`, that waits for the reference's.
- **server**: push events, qaboard.yaml read in a private repository, manual jobs, batches that a GitLab job runs.
- **identity**: jobs that send results with their ID token, and signing in with GitLab.
- **accept**: `/qa accept`: a developer who can't merge into `main` tries to accept a regression, also from another merge request, then a maintainer accepts it, GitLab merges, and `main` passes.
- **comments**: what GitLab says of comments and their authors, that `/qa accept` relies on.

What we learnt: [FACTS.md](FACTS.md).

**Needs** Linux (jobs use the host's network), Docker, [uv](https://docs.astral.sh/uv/), `git`, `openssl`, and what `tests/scripts/dev.py` needs. Ports 5480
(`RW_GITLAB_PORT`) and 5450-5455 (`RW_QABOARD_PORT`). GitLab is on HTTPS with a certificate of a CA made for the run. State and tokens are in
`.state/`, which git ignores.

**Costs** (December 2026, 4 CPUs): 12 minutes, 4 of them for GitLab to start and make a token. 3 GB of memory for GitLab. 7.3 GB of images on disk (GitLab 5.2,
`python:3.12` 1.6, the runner and its helper 0.5; 2 GB to download), 0.6 GB of data, 70 MB of wheels in `.state/`. `run.sh` leaves the images and the wheels:
`docker image rm` those you don't keep.

**Versions**: in `lab.py`. GitLab and GitLab Runner 19.7.0, jobs in `python:3.12`. The jobs install this checkout's `qaboard` from wheels, without
the network.

Not checked: gitlab.com, older versions, what GitLab sells (merged results pipelines, merge trains, approval rules, external status checks).
