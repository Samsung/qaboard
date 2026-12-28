# What we learnt

Each with how we know it. December 28, 2026: Slurm 24.11.5, OpenPBS 23.06.06, Son of Grid Engine 8.1.9, HTCondor 25.0.17,
OAR 2.6.1, dask-jobqueue 0.9.0, distributed 2026.11.0, Docker on Linux 6.18 with cgroup v1.

## Dask and dask-jobqueue
- **dask-jobqueue doesn't replace jobs that end.** With `walltime: 00:01:00` and runs of 10 minutes, `squeue` was empty after
  70 s and nothing was submitted again. `qa batch` does it now (`qaboard/runners/worker_jobs.py`).
- **Dask runs finished tasks again** when the worker that has their result is gone and someone holds their future. On Grid
  Engine, runs 1 to 4 of 8 were done again on each new job. `distributed.wait`'s timeouts keep futures alive until Python's garbage
  collector runs: call `future.release()` (`test_finished_runs_are_forgotten`).
- **Importing dask_jobqueue replaces the SIGINT handler** with `sys.exit()`: Ctrl-C exits with 0 (`dask_jobqueue/runner.py`, line 18).
- **It gives a new job the name of a job it lost**, and doesn't start it if it still has the old one in `cluster.workers`.
- **Jobs that end together use up the 4 tries of a run at once.** On OpenPBS, 3 worker jobs reached their time limit within 20 ms: Dask
  gave the runs of the first to the second, then to the third, and marked runs as failed (`4 workers died while trying to run it`)
  in the second round. We count tries lost within 5 s as one (`lost_together`).
- **Keep its nanny.** With `--no-nanny`, workers that got SIGTERM while they closed hung (`CancelledError` in `Worker.close`, then nothing). On
  HTCondor, which waits 10 minutes before it kills, they held all the slots 4 minutes later.
- **When `qa batch` is killed with SIGKILL**, its worker jobs end by themselves: none was left after 34 s (check `qa_batch_dies`).
- **It doesn't quote paths**: `sbatch: error: Invalid directive found in batch script: project` for `/home/me/my project (v2)`.

## The environment of jobs isn't private
- On OpenPBS and HTCondor, another user (`nobody`) read a token in the environment of alice's job, with `qstat -f` and `condor_q -allusers -long`. `qa batch --no-wait`
  used to send it that way. Now the driver reads it from a file that only its user can read, and deletes it (`write_driver_env`).
- `scontrol show job` doesn't show it on Slurm.

## Slurm
- When a job ends, its processes get SIGTERM and then SIGKILL within about a second, whatever `KillWait`: the batch script's bash
  dies of the first, and the job is over (`stepd_cleanup` 1 s after `CANCELLED ... DUE TO TIME LIMIT` in slurmd's log). Runs have no time to
  say why they stop.
- Over its memory, the kernel kills the biggest process, usually the run: the worker job and its other runs go on.
- The memory cgroup is the job's: a run of 57 MB next to one that was killed read a peak of 953 MB and 1 kill. QA-Board doesn't
  show it for Dask's runs anymore.
- `module: command not found` in jobs: their shell isn't a login shell. `source /etc/profile.d/modules.sh` first.
- `Gres=gpu:1` with `File=/dev/zero` is enough for Slurm to hand out a fake GPU, with `CUDA_VISIBLE_DEVICES=0`.
- A time limit of 1 minute was enforced after 66 to 70 s.

## OpenPBS
- Built from source (about 5 minutes on 4 busy cores): there's no official image, and the release has no Debian package.
- It doesn't limit memory by default: a job that asked for 954 MB used 3 GB. With `$enforce mem` in mom's configuration, the whole job is killed:
  `=>> PBS: job killed: mem 3291544kb exceeded limit 976896kb`.
- A time limit of 60 s was enforced after 76 to 80 s: `=>> PBS: job killed: walltime 76 exceeded limit 60`.
- **`qsub -V` does nothing in 23.06.06**, in a script or on the command line: `env_array_to_varlist` (`src/cmds/qsub.c`) always returns NULL. It's fixed on
  `master`. `qsub -v NAME` works, but refuses values with quotes (`cannot send environment with the job`). `PATH` is always mom's. The runs of
  `--no-wait` said `qa: not found`.
- Only managers and operators cancel other people's jobs, root isn't one: `qdel: Unauthorized Request 27.controller`. The server's account needs
  `qmgr -c 'set server operators += qaboard@<host>'`.
- The jobs' logs are copied once they end, as `<id>.<server>.ER` and `.OU`: up to 15 s after the worker died here.

## Grid Engine
- dask-jobqueue doesn't ask for `cores` nor `memory`: without `-pe smp 2`, a job of 1 slot does 2 runs. (Its `SGEJob` only writes
  `queue`, `project`, `resource_spec` and `walltime`.)
- `h_vmem` limits address space: a run over it got a Python `MemoryError`. It's per slot: 1G with 2 slots is 2G for the job.
- Nothing in the job's log says why it was killed: `qacct -j <id>` does (`failed 37 : qmaster enforced h_rt, h_cpu, or h_vmem limit`), some
  seconds later, where the cell's `common` folder is shared.
- Execution hosts can't submit jobs by default: with `--no-wait`, `denied: host "node2" is not a submit host`. `qconf -as <host>`.
- The jobs of a dead node stay in the queue, being deleted (`dr`), until it's back.
- It refuses hosts whose address resolves to another name (`access denied (client IP resolved to host name ...)`), as Docker's DNS does: hence
  the names in `/etc/hosts` (`common/container-setup.sh`).

## HTCondor
- It has no walltime: `allowed_execute_duration` (seconds) puts the job on hold, `The job exceeded allowed execute duration of 01:00`. Jobs on hold
  stay in the queue: we count them as ended, and cancel them.
- Why is in the job's event log (`worker-<id>.log` with dask-jobqueue), on the line after `Job was held.`
- It uses cgroups to limit memory where it can. Not in these containers (`Cgroup cpu,cpuacct// is not writeable, cannot use cgroups`): a job that asked for 953 MB used 3131.
  With the policy `HOLD_IF_MEMORY_EXCEEDED`: `memory usage exceeded request_memory`, but only
  when the job reports its usage, every `STARTER_UPDATE_INTERVAL` (set to 5 s here; it had no value): a run of a minute went over its memory without being stopped.
- Machines that only run jobs can't submit any: the driver of `--no-wait` runs in the `local` universe, on the machine where you submit it.
- Jobs get their own `/tmp` (`MOUNT_UNDER_SCRATCH`): `Cannot access initial working directory` for a project in `/tmp`.

## OAR
- Its own packages in Debian 13 work with PostgreSQL 17. No cpusets here (nodes are containers of one machine), so nothing about limiting cores or memory was checked.
- dask-jobqueue leaves its jobs' logs in the folder where they are submitted, as `OAR.<name>.<id>.stderr`, whatever `log_directory`. We give `-O` and `-E`.
- `oardel` returns before the jobs end, and ends them one after the other. The workers went first, and the driver gave their runs to the next ones, which
  told QA-Board they were running, after the batch was stopped. The driver is now cancelled first, on every scheduler.
- The job's log only says `## OAR [2026-12-28 07:31:13] Job 1 KILLED ##`. `oarstat -fj 1` says why: `WALLTIME: Job [1] reached its walltime`.
- A time limit of 60 s was enforced after 70 s.
