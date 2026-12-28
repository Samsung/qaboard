"""./run.sh [story...] [--keep | --down]: README.md"""
import argparse
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor

import lab
from stories import STORIES, World


def main() -> int:
  parser = argparse.ArgumentParser(description="QA-Board on a real GitLab, with a real runner")
  parser.add_argument('stories', nargs='*', metavar='story', help=f"Default: all of {', '.join(STORIES)}")
  parser.add_argument('--keep', action='store_true', help="leave GitLab, its runner and QA-Board up, to look around or to run again faster")
  parser.add_argument('--down', action='store_true', help="remove what --keep left")
  args = parser.parse_args()
  if args.down:
    lab.down()
    return 0
  if unknown := set(args.stories) - set(STORIES):
    parser.error(f"unknown: {', '.join(unknown)}. Stories: {', '.join(STORIES)}")
  names = args.stories or list(STORIES)

  started = time.time()
  qaboard = lab.QABoard()
  failed = True
  try:
    lab.make_certificates()
    lab.make_wheels()
    root = lab.gitlab_up()
    lab.runner_up(root)
    qaboard.up()
    qaboard.reachable_from_gitlab()
    world = World(root, qaboard)
    ready = time.time()
    lab.say(f"up in {ready - started:.0f}s: {', '.join(names)}")

    def tell(name: str) -> None:
      try:
        STORIES[name](world)
      except Exception as e:
        traceback.print_exc()
        world.check(name, "the story reaches its end", False, f"{type(e).__name__}: {e}")
    # at the same time: they mostly wait for pipelines, that the runner takes three at a time
    with ThreadPoolExecutor(len(names)) as pool:
      list(pool.map(tell, names))

    print()
    for story in names:
      for of, what, ok, got in world.results:
        if of == story:
          print(f"{'✓' if ok else '✗'} {story:<24} {what}" + ('' if ok else f"\n    got: {got[:600]}"))
    bad = sum(not ok for _, _, ok, _ in world.results)
    print(f"\nGitLab CE {lab.GITLAB_VERSION}: {len(world.results) - bad} checks passed, {bad} failed, in {time.time() - ready:.0f}s (and {ready - started:.0f}s to start)")
    memory = lab.docker('stats', '--no-stream', '--format', '{{.MemUsage}}', lab.SERVER)
    print(f"GitLab uses {memory.split(' /')[0]} of memory")
    failed = bool(bad)
  finally:
    if args.keep:
      print(f"GitLab: {lab.GITLAB} (root, password: docker exec {lab.SERVER} grep ^Password: /etc/gitlab/initial_root_password)\n"
            f"QA-Board: {lab.QABOARD} (admin / qaboard-dev), state in {lab.STATE}. Remove them: ./run.sh --down")
    else:
      lab.say("cleaning up")
      lab.down()
  return 1 if failed else 0


if __name__ == '__main__':
  sys.exit(main())
