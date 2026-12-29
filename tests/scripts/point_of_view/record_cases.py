#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""
Saves the API's answers that a point of view is made from (the comparison, the project's metrics) as cases/<name>.json,
from the development server (seed, then record_stories.py). `evaluate.py` replays them without a server. What the right
answer is, is written by hand in cases/expected.yaml.

  uv run tests/scripts/point_of_view/record_cases.py
"""
import hashlib
import json
import subprocess
import urllib.parse
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
SERVER = 'http://localhost:5151'
CASES = Path(__file__).parent / 'cases'


def sha(project: str, commit_id: str) -> str:
  """docs-media/seed.py's shas of the stories' commits"""
  return hashlib.sha1(f'{project}:{commit_id}'.encode()).hexdigest()


def branch_head(name: str, ref: str) -> str:
  return subprocess.run(['git', 'rev-parse', ref], cwd=REPO / '.dev' / 'seed' / name, capture_output=True, text=True, check=True).stdout.strip()


ISP, SDK, GATEWAY, SLAM = 'kitefin/camera-isp', 'kitefin/fleet-sdk', 'kitefin/inference-gateway', 'kitefin/slam'
# name: (project, commit[, reference]). Branches name the main they left, else it's the latest: main moved on since
STORIES = {
  'halos-behind-better-psnr': (ISP, sha(ISP, 'bilateral-denoise'), sha(ISP, 'ci-nightly-isos')),
  'halo-clamp': (ISP, sha(ISP, 'halo-clamp')),
  'refactor-no-change': (ISP, sha(ISP, 'refactor-stages')),
  'fast-path-breaks-tests': (SDK, sha(SDK, 'varint-fast-path')),
  'deleted-tests': (SDK, sha(SDK, 'green-ci'), sha(SDK, 'closest-robot')),
  'crc-table': (SDK, sha(SDK, 'crc-table')),
  'p99-behind-fine-average': (GATEWAY, sha(GATEWAY, 'cache-shared'), sha(GATEWAY, 'batch-overflow-fix')),
  'heavy-tail-only': (GATEWAY, sha(GATEWAY, 'payload-copy')),
  'latency-noise-only': (GATEWAY, sha(GATEWAY, 'config-struct')),
  'slam-false-loop-closures': (SLAM, sha(SLAM, 'merge-loop-closure')),
  'slam-trusts-icp': (SLAM, sha(SLAM, 'imu-trust-icp')),
  'slam-imu-revert': (SLAM, sha(SLAM, 'imu-revert')),
}


def get(path: str, **params) -> dict:
  token = (REPO / '.dev' / 'token').read_text().strip()
  url = f"{SERVER}/api/v1/{path}?{urllib.parse.urlencode(params)}"
  with urllib.request.urlopen(urllib.request.Request(url, headers={'Authorization': f'Bearer {token}'})) as r:
    return json.load(r)


def main():
  seeded = {
    'night-regressions-and-crashes': ('dev/photo-suite', branch_head('photo-suite', 'feat/guided-denoise')),
    'all-better': ('dev/image-pipeline', branch_head('image-pipeline', 'feat/stronger-denoise')),
    'varint-breaks-a-test': ('dev/test-suite', branch_head('test-suite', 'perf/table-varint')),
    'seeded-lower-sharpening': ('dev/image-pipeline', branch_head('image-pipeline', 'main~1')),
    'seeded-flaky-upload': ('dev/test-suite', branch_head('test-suite', 'main')),
  }
  for name, (project, commit, *reference) in {**seeded, **STORIES}.items():
    comparison = get(f'commit/{commit}/compare', project=project, batch='default', **({'reference': reference[0]} if reference else {}))
    if reference:
      # what people would have seen: the latest of main
      comparison['reference'].update(requested='main', type='branch')
    data = get('project', project=project)
    ref = comparison['reference']
    failed = any(t['is_failed'] for t in comparison['tests'])
    outputs = {}
    if failed and ref.get('id'):
      batch = get(f"commit/{ref['id']}", project=project, batch=ref['batch'], metrics='{}')['batches'][ref['batch']]
      outputs = {k: {'id': o['id'], 'is_failed': o['is_failed']} for k, o in batch['outputs'].items()}
    case = {'project': project, 'commit': commit, 'compare': comparison,
            'metrics': {k: data.get(k) for k in ('qatools_metrics', 'metrics_definitions')}, 'reference_outputs': outputs}
    (CASES / f'{name}.json').write_text(json.dumps(case, separators=(',', ':'), ensure_ascii=False) + '\n')
    print(f"{name}: {comparison['status']}, {len(comparison['tests'])} runs vs {ref.get('id', '')[:8]}, {(CASES / f'{name}.json').stat().st_size // 1000} kB")


if __name__ == '__main__':
  main()
