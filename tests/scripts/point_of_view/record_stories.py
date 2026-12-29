#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml>=6", "requests>=2.31", "jsonschema>=4.21", "psutil>=5.9"]
# ///
"""
Runs a few commits of the stories in examples/ on the development server (tests/scripts/dev.py up), for the evaluation of
the commit page's point of view: their numbers are really computed, and the stories say what matters in each.
Then `record_cases.py` saves what the server answers about them.

  uv run tests/scripts/point_of_view/record_stories.py [--project image-quality]

It reuses docs-media/seed.py's reading of stories and workspaces, without its docker stack: no milestones, no times
to simulate. The photos and the detector's weights are downloads: runs that need them are left out, and
detection-eval isn't run here (its case is written by hand, cases/README.md).
"""
import argparse
import sys
from pathlib import Path

import requests
import yaml

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / 'docs-media'))
import seed  # noqa: E402

SERVER = 'http://localhost:5151'
# commits in the story's order: each is compared with the latest one before it on main
COMMITS = {
  'image-quality': ['filmic', 'refactor-stages', 'ci-nightly-isos', 'bilateral-denoise', 'merge-bilateral', 'halo-clamp'],
  'software-quality': ['grid-docs', 'varint-fast-path', 'closest-robot', 'green-ci', 'isolate-registry', 'crc-table'],
  'serving-latency': ['batch-overflow-fix', 'cache-shared', 'docs-gate', 'payload-copy', 'config-struct'],
  'robotics-3d': ['fw-26-08', 'merge-loop-closure', 'loop-overlap', 'imu-trust-icp', 'imu-revert'],
}


class Workspace(seed.Workspace):
  token = ''

  def checkout(self, commit):
    super().checkout(commit)
    # results are sent to the server, not saved in the demo stack's storage; no photos: they are downloads
    path = self.dir / 'qaboard.yaml'
    path.write_text(yaml.safe_dump({**yaml.safe_load(path.read_text()), 'storage': 'upload'}, sort_keys=False, allow_unicode=True))
    batches = self.dir / 'qa' / 'batches.yaml'
    config = yaml.safe_load(batches.read_text())
    config['ci']['inputs'] = [i for i in config['ci']['inputs'] if not str(i).startswith('photos/')]
    batches.write_text(yaml.safe_dump(config, sort_keys=False))

  def env(self, *args, **kwargs):
    return {**super().env(*args, **kwargs), 'QABOARD_TOKEN': self.token}


def main():
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument('--project', choices=list(COMMITS), action='append')
  parser.add_argument('--workspace', type=Path, default=REPO / '.dev' / 'point-of-view')
  parser.add_argument('--jobs', type=int, default=3)
  parser.add_argument('--commit', action='append', help="Only these commits of the story")
  args = parser.parse_args()
  Workspace.token = (REPO / '.dev' / 'token').read_text().strip()
  for name in args.project or COMMITS:
    story = seed.Story(REPO / 'examples' / name / 'story.yaml', seed.default_t0())
    ws = Workspace(story, args.workspace, SERVER, args.jobs, verbose=False)
    ws.prepare()
    for commit_id in [c for c in COMMITS[name] if not args.commit or c in args.commit]:
      commit = story.commits[commit_id]
      ws.checkout(commit)
      person = story.people[commit.author]
      r = requests.post(f'{SERVER}/api/v1/commit/', headers={'Authorization': f'Bearer {ws.token}'}, json={
        'project': story.id, 'project_root': story.id, 'commit_sha': commit.sha, 'commit_branch': commit.branch,
        'commit_committer_name': person['name'], 'commit_committer_email': person['email'],
        'commit_authored_datetime': seed.iso(commit.at), 'commit_parents': [story.commits[p].sha for p in commit.parents],
        'commit_message': commit.message, **ws.cli_config(commit),
      })
      r.raise_for_status()
      # runs that miss their targets or crash are part of the stories
      code, output = ws.qa(['batch', 'ci'], ws.env(commit, 'ci', 'ci'))
      print(f"{story.id} {commit_id} {commit.sha[:8]} on {commit.branch}: qa batch ci exited with {code}", flush=True)
      if 'Traceback' in output or code not in (0, 1):
        print(seed.tail(output, 25), flush=True)


if __name__ == '__main__':
  main()
