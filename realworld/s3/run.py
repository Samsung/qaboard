"""
QA-Board on real S3 servers: starts each in a container, asks it what QA-Board asks of a storage (checks.py), then runs
QA-Board on it (product.py: nginx, 4 backend processes, the image server, `qa`), and prints a table. Started by run.sh.

  run.sh                       all of them
  run.sh minio garage          some
  run.sh --storage-only        only the storage's checks, without a QA-Board server
  run.sh --only policy,roles   some checks (implies --storage-only)
  run.sh --moto                also what the unit tests use instead: the hostile requests it lets through
  run.sh --keep                leaves it all up, with the runs, to look around. RW_WEBAPP=<webapp/build's full path>: the web app too
  run.sh --write               updates RESULTS.md
  run.sh --down                stops and removes what --keep left

Exits with 1 when a check fails.
"""
import argparse
import datetime
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Dict, List

from providers import MOTO, PREFIX, PROVIDERS, TOOLS_IMAGE, docker

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
MARKS = {'pass': '✓', 'n/a': '–', 'fail': '✗', 'differs': '≠'}


def say(message: str) -> None:
  print(message, flush=True)


def prepare(stack) -> None:
  """The checks call the backend's code: with the environment of the stack's server (its database, its keys)"""
  os.environ.update(stack.environment())
  sys.path.insert(0, str(REPO / 'backend'))


def storage_checks(name: str, only: str) -> dict:
  """In a process of its own: some checks change the environment, and several storages are checked at once"""
  result = subprocess.run([sys.executable, '-W', 'ignore', str(HERE / 'run.py'), '--worker', name, *(['--only', only] if only else [])],
                          capture_output=True, text=True, env=os.environ)
  lines = result.stdout.splitlines()
  for line in lines:
    if line.startswith('  '):
      say(line)
  if result.returncode != 0 or not lines or not lines[-1].startswith('{'):
    raise RuntimeError(f"the checks of {name} stopped: {(result.stdout + result.stderr)[-3000:]}")
  return json.loads(lines[-1])


def table(results: Dict[str, dict], providers: list) -> List[List[str]]:
  labels: Dict[str, str] = {}
  for found in results.values():
    for id_, check in found.items():
      labels.setdefault(id_, check['label'])
  return [[label, *(MARKS[results[p.name][id_]['result']] if id_ in results[p.name] else '' for p in providers)] for id_, label in labels.items()]


def print_table(rows: List[List[str]], providers: list) -> None:
  width = max(len(row[0]) for row in rows)
  widths = [max(len(p.label), 1) for p in providers]
  say(f"\n{'':{width}}  {'  '.join(p.label for p in providers)}")
  for row in rows:
    say(f"{row[0]:{width}}  {'  '.join(mark.center(w) for mark, w in zip(row[1:], widths))}")


def write(results: Dict[str, dict], providers: list, measures: Dict[str, dict]) -> None:
  md = [
    "# Results", "",
    f"Written by `run.sh --write` on {datetime.date.today():%B %-d, %Y}. ✓ works, ≠ works otherwise than on AWS (below), – not applicable, ✗ fails.", "",
    f"| | {' | '.join(p.label for p in providers)} |", f"|---|{'|'.join(':-:' for _ in providers)}|",
    f"| Version | {' | '.join(p.version for p in providers)} |",
    f"| Image, on disk | {' | '.join(measures[p.name].get('image', '') for p in providers)} |",
    f"| Memory, after the checks | {' | '.join(measures[p.name].get('memory', '') for p in providers)} |",
    *(f"| {' | '.join(row)} |" for row in table(results, providers)), "",
    "## What each said", "",
  ]
  for p in providers:
    md += [f"### {p.label} {p.version}", ""]
    md += [f"- {MARKS[check['result']]} {check['label']}: {' '.join(check['detail'].split())}" for check in results[p.name].values() if check['detail']]
    md.append("")
  (HERE / 'RESULTS.md').write_text('\n'.join(md).rstrip() + '\n')
  say(f"Wrote {HERE / 'RESULTS.md'}")


def image_size(image: str) -> str:
  if not image:
    return ''
  for line in docker('images', '--format', '{{.Repository}}:{{.Tag}} {{.Size}}').splitlines():
    if line.startswith(f'{image} '):
      return line.split(' ', 1)[1]
  return ''


def main() -> int:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument('providers', nargs='*', metavar='|'.join(PROVIDERS), help="which ones (all)")
  for flag in ('--storage-only', '--moto', '--keep', '--write', '--down'):
    parser.add_argument(flag, action='store_true')
  parser.add_argument('--only', default='')
  parser.add_argument('--worker', help=argparse.SUPPRESS)
  args = parser.parse_args()
  if args.worker:
    sys.path.insert(0, str(REPO / 'backend'))
    import checks
    say(json.dumps(checks.run({**PROVIDERS, 'moto': MOTO}[args.worker], [c for c in args.only.split(',') if c] or None, say)))
    return 0
  if unknown := [n for n in args.providers if n not in PROVIDERS]:
    parser.error(f"unknown: {', '.join(unknown)}")

  from stack import NGINX_IMAGE, Stack
  chosen = [PROVIDERS[n] for n in args.providers or PROVIDERS]
  storage_only = args.storage_only or bool(args.only)
  stack = Stack([p.endpoint for p in [*PROVIDERS.values(), MOTO]])

  def down():
    stack.down()
    docker('rm', '-f', '-v', PREFIX + 'storage-proxy', PREFIX + 'setup', check=False)
    docker('volume', 'rm', '-f', PREFIX + 'setup', PREFIX + 'setup-iam', check=False)
    for p in [*PROVIDERS.values(), MOTO]:
      p.stop()
  down()  # what an interrupted run, or --keep, left
  if args.down:
    return 0

  started, results, measures = time.time(), {}, {}
  try:
    for image in dict.fromkeys([TOOLS_IMAGE, NGINX_IMAGE, *(p.image for p in chosen)]):
      if not docker('images', '-q', image).strip():
        say(f"Pulling {image}")
        docker('pull', '-q', image)
    # the database and the keys the backend's code reads, and for the product the whole server
    stack.up(server=not storage_only)
    prepare(stack)
    for p in [*chosen, *([MOTO] if args.moto else [])]:
      say(f"{p.label} {p.version}: started in {p.start():.0f} s")
    checked = [*chosen, *([MOTO] if args.moto else [])]
    with ThreadPoolExecutor(3) as pool:
      for p, found in zip(checked, pool.map(lambda p: storage_checks(p.name, args.only), checked)):
        results[p.name] = found
    if not storage_only:
      import load
      import product
      import proxies
      import setup
      for p in chosen:
        say(f"\nQA-Board on {p.label}")
        on = product.Product(stack, p)
        results[p.name].update(setup.run(p))
        results[p.name].update(proxies.run(p))
        results[p.name].update(product.run(on, keep=args.keep))
      # the quota is the server's: once is enough
      first = product.Product(stack, chosen[0])
      first.sha = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=first.workdir, capture_output=True, text=True).stdout.strip()
      results[chosen[0].name].update(load.run(stack, first))
    for p in checked:
      measures[p.name] = {"memory": p.memory(), "image": image_size(p.image)}
  except KeyboardInterrupt:
    return 130
  finally:
    if args.keep:
      say(f"\nLeft up (`run.sh --down` removes it): {stack.describe()}")
    else:
      down()

  print_table(table(results, checked), checked)
  failures = [(p, check) for p in chosen for check in results[p.name].values() if check['result'] == 'fail']
  for p, check in failures:
    say(f"\n✗ {p.label}, {check['label']}: {check['detail']}")
  if args.moto:
    say("\nmoto's failures are what the unit tests can't see: they don't count.")
  if args.write:
    write(results, checked, measures)
  say(f"\n{'FAILED' if failures else 'All good'}: {sum(len(r) for r in results.values())} checks in {(time.time() - started) / 60:.1f} min")
  return 1 if failures else 0


if __name__ == '__main__':
  sys.exit(main())
