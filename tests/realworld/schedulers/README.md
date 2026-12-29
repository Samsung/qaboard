# QA-Board on real job schedulers

`qa batch` on small real clusters of Slurm, OpenPBS, Grid Engine, HTCondor and OAR: a controller, a login node and two
compute nodes, in containers, with a shared folder. The real `qa` of this checkout, and the real server (`tests/scripts/dev.py`).

```bash
./run.sh                    # all of them, one after the other
./run.sh slurm              # one
./run.sh slurm --keep       # leaves it up, and prints how to get a shell on its login node
./run.sh pbs --only runs --only time_limit
```

It prints a table of what passed, exits with 1 if something didn't, and cleans up. It needs Linux, Docker (privileged
containers: Slurm puts jobs in cgroups) and [uv](https://docs.astral.sh/uv/), and what `tests/scripts/dev.py` needs.

## What it checks
On each: `qa doctor`; runs on the nodes, with the user's environment and odd file names; 120 short runs; runs that
raise, exit, segfault, use too much memory; worker jobs that reach their time limit, are cancelled, or whose node dies; `Ctrl-C`;
`--no-wait`; stopping from the web app; a wrong queue; jobs that can't start; a project in a folder with spaces. On
Slurm also: a GPU (a fake one), modules, system metrics, a project without a shared folder, `qa optimize`.

Each check is a function of `run.py`, whose docstring says what must be true. `lab.py` starts the clusters;
`<scheduler>/runner.yaml` has the settings that the docs give.

Not checked: LSF and Moab (they need a license), real GPUs, cgroup v2 (it ran on a machine with v1), accounting, preemption.

## Versions, time and disk
| | Version | Image | Checks | Time |
|---|---|---|---|---|
| Slurm | 24.11.5 (Debian 13) | 382 MB | 22 | 12 min |
| OpenPBS | 23.06.06, built from source | 758 MB | 17 | 11 min |
| Grid Engine | Son of Grid Engine 8.1.9 (Debian 13) | 485 MB | 17 | 13 min |
| HTCondor | 25.0.17, its `htcondor/mini` image | 1.5 GB | 17 | 11 min |
| OAR | 2.6.1 (Debian 13) | 788 MB | 16 | 10 min |

On December 28, 2026, with 4 busy cores. In all about 4 GB of images, 4.8 GB of build cache (`docker builder prune`), and 0.5 GB in `.work/` (a python, qa,
the runs). A cluster uses less than 1 GB of memory at rest, and up to 3 GB when a run uses too much on purpose. The first run builds the images: 5 minutes for OpenPBS.

Behind a proxy, give the image builds what they need, e.g. `REALWORLD_BUILD_ARGS="--network host --build-arg HTTPS_PROXY=..."`.
`REALWORLD_PORT` is the server's port (5171). What we learnt: [FACTS.md](FACTS.md).
