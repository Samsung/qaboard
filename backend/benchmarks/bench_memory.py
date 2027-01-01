#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""
The memory of the server's processes, under the real uwsgi.ini: once started, then after requests to the endpoints of
bench_api.py, on its database (--seed it first, there).

  (cd backend && uv sync)        # uwsgi and the backend's dependencies: C headers, see backend/tests/TESTING.md
  uv run backend/benchmarks/bench_memory.py                    # 8 processes, like production.env
  uv run backend/benchmarks/bench_memory.py --processes 2 --rounds 20
  uv run backend/benchmarks/bench_memory.py --backend /tmp/qaboard-base/backend    # another checkout, with its own .venv

The workers are forked from uWSGI's master, once it imported the app: they share its memory until they write to it.
- PSS: a page shared by N processes counts for 1/N in each. The total is what the server really takes.
- USS: what a process shares with no other, i.e. what one more worker costs. RSS counts shared pages in each process.
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

HTTP = 'http://127.0.0.1:3001'  # uwsgi.ini's http-socket

# In the backend's environment: a token and the URLs that bench_api.py times
CASES = """
import json, sys
sys.path.insert(0, 'benchmarks')
import backend, bench_api
from urllib.parse import urlencode
sha, _ = bench_api.latest_commit()
urls = [f"{url}?{urlencode(params)}" if params else url for _, url, params, *options in bench_api.cases(sha) if 'cold' not in options]
print(json.dumps({"token": bench_api.bench_user_token(), "urls": urls}))
"""


def processes(pid: int) -> list:
  found = [pid]
  for task in Path(f'/proc/{pid}/task').iterdir():
    for child in (task / 'children').read_text().split():
      found += processes(int(child))
  return found


def memory(pid: int) -> dict:
  sizes = {}
  for line in Path(f'/proc/{pid}/smaps_rollup').read_text().splitlines()[1:]:
    name, size, *_ = line.split()
    sizes[name.rstrip(':')] = int(size) / 1024
  return {"pss": sizes['Pss'], "rss": sizes['Rss'], "uss": sizes['Private_Clean'] + sizes['Private_Dirty']}


def report(when: str, master: int) -> None:
  first, *workers = [memory(pid) for pid in processes(master)]
  mean = lambda key: sum(w[key] for w in workers) / len(workers)
  total = first['pss'] + sum(w['pss'] for w in workers)
  print(f"{when:<22} total {total:6.0f} MB (PSS)   master {first['uss']:4.0f} MB   each worker {mean('uss'):4.0f} MB of its own (USS), {mean('rss'):4.0f} RSS", flush=True)


def get(url: str, token: str = '') -> None:
  request = urllib.request.Request(HTTP + url, headers={'Authorization': f'Bearer {token}'} if token else {})
  with urllib.request.urlopen(request, timeout=300) as response:
    response.read()


def main():
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument('--db', default=os.environ.get('BENCH_DB', 'postgresql://qaboard@localhost:5433/qaboard_bench'))
  parser.add_argument('--backend', type=Path, default=Path(__file__).resolve().parent.parent)
  parser.add_argument('--processes', type=int, default=8)
  parser.add_argument('--rounds', type=int, default=2, help='how many times each worker answers each URL, on average')
  args = parser.parse_args()
  url = urlparse(args.db)
  with tempfile.TemporaryDirectory() as folder:
    env = {
      **os.environ, 'UWSGI_PROCESSES': str(args.processes), 'SECRET_KEY': 'benchmark', 'QABOARD_LOG_LEVEL': 'ERROR',
      'QABOARD_DB_HOST': url.hostname or 'localhost', 'QABOARD_DB_PORT': str(url.port or 5432), 'QABOARD_DB_USER': url.username or 'qaboard',
      'QABOARD_DB_PASSWORD': url.password or '', 'QABOARD_DB_NAME': url.path.lstrip('/'),
      'QABOARD_DATA_DIR': os.environ.get('QABOARD_DATA_DIR', folder), 'REDIS_HOST': os.environ.get('REDIS_HOST', '127.0.0.1'),
    }
    folder_bin = args.backend.resolve() / '.venv' / 'bin'
    output = subprocess.run([folder_bin / 'python', '-c', CASES], cwd=args.backend, env=env, check=True, stdout=subprocess.PIPE, text=True).stdout
    cases = json.loads(output.splitlines()[-1])
    logs = open(Path(folder) / 'uwsgi.log', 'w+')
    server = subprocess.Popen([folder_bin / 'uwsgi', '--listen', '100', '--ini', 'uwsgi.ini'], cwd=args.backend, env=env, stdout=logs, stderr=logs)
    try:
      while True:
        if server.poll() is not None:
          logs.seek(0)
          sys.exit(f"uWSGI stopped:\n{logs.read()[-3000:]}")
        try:
          get('/api/v1/health')
          break
        except OSError:
          time.sleep(0.1)
      time.sleep(2)
      report('started', server.pid)
      requests = cases['urls'] * (args.rounds * args.processes)
      with ThreadPoolExecutor(4 * args.processes) as pool:
        list(pool.map(lambda url: get(url, cases['token']), requests))
      time.sleep(1)
      report(f"{len(requests)} requests later", server.pid)
    finally:
      server.terminate()
      server.wait(60)


if __name__ == '__main__':
  main()
