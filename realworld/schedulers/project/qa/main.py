"""
What a run does is in its configuration, to see what happens on a cluster when it goes well, or not:
seconds, fails (exception, exit, segfault, killed), allocate_mb, ignores_sigterm.
"""
import json
import os
import signal
import socket
import sys
import time
from pathlib import Path


def run(context):
  params = context.params
  started = time.time()
  print(f"{context.rel_input_path} on {socket.gethostname()}, as {os.environ.get('USER')}")
  if params.get('ignores_sigterm'):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)

  memory = []
  for _ in range(params.get('allocate_mb', 0) // 50):
    memory.append(b'x' * (50 << 20))
    print(f"allocated {len(memory) * 50} MB", flush=True)
    time.sleep(0.1)
  time.sleep(params.get('seconds', 0))

  fails = params.get('fails')
  if fails == 'exception':
    raise ValueError("this input has no pixels")
  if fails == 'exit':
    sys.exit(3)
  if fails == 'segfault':
    os.kill(os.getpid(), signal.SIGSEGV)
  if fails == 'killed':
    os.kill(os.getpid(), signal.SIGKILL)

  # for the checks: the runs that ended, each time they did, and what they saw
  with open('output/ended.txt', 'a') as f:
    f.write(f"{context.output_dir}\n")
  names = ('SLURM_JOB_ID', 'PBS_JOBID', 'JOB_ID', 'OAR_JOB_ID', '_CONDOR_JOB_AD', 'CUDA_VISIBLE_DEVICES', 'DENOISER_VERSION', 'MY_SETTING', 'VIRTUAL_ENV', 'DISPLAY')
  report = {"host": socket.gethostname(), "python": sys.executable, "cwd": os.getcwd(), "cpus": len(os.sched_getaffinity(0)),
            "env": {name: os.environ[name] for name in names if name in os.environ}}
  Path(context.output_dir, 'report.json').write_text(json.dumps(report, indent=2))
  return {"runtime": time.time() - started, "psnr": 30 + len(str(context.rel_input_path)) / 10 - (params.get('strength', 0) - 0.3) ** 2, "is_failed": False}
