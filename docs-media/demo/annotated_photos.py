#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["qaboard", "requests", "pyyaml", "pillow>=10.1", "numpy>=1.26", "onnxruntime==1.31.0", "onnx==1.23.2"]
#
# [tool.uv.sources]
# qaboard = { path = "../..", editable = true }
# ///
"""
Photos annotated by three people from two projects, a collection of their regions, and the detector's runs on both, for the
shots of docs-media/shots/annotations.spec.ts.

  uv run docs-media/demo/annotated_photos.py create           # on the restored demo stack
  uv run docs-media/demo/annotated_photos.py create --force   # delete them first, then create them again
  uv run docs-media/demo/annotated_photos.py delete

**Computed, not made up.** The photos and their labels are the detector example's (examples/detection-eval: CC0 or public
domain). Its models really run on them: the first time, it downloads the weights and exports them to ONNX (a few
minutes, in --cache). What the annotations' descriptions say was checked on those runs.

- `<storage>/datasets/street/`: 5 photos, inputs of both `kitefin/detector` and `kitefin/camera-isp`.
- Sets, seen from both projects: `labels/road-users` (Mira, the example's labels over 32x32 pixels, everyone edits),
  `review/missed` (Arjun: regions to look at, with why), `noise/flat-areas` and `noise/texture` (Ines, from the camera ISP).
- The collection `street/missed` of the detector, from the regions of `review/missed`.
- Batch `street` (each photo) and `street-regions` (each region) of demo/street/, on two commits of the detector's story: the
  fp32 release on `main`, and the first int8 model on `quant/int8`.

Nothing of it is in the snapshot: annotations.spec.ts creates it before its shots, and deletes it after.

Without the demo stack (tests/scripts/dev.py), give the server and its database, and create what the snapshot has:
  uv run docs-media/demo/annotated_photos.py create --server http://localhost:5151 --database-url postgresql://... \\
    --storage .dev/results --t0 2026-12-03T16:00Z --create-commits
It writes the demo facts the shots need in <storage>/.qaboard-demo/demo.json (DEMO_META) when they aren't there.
"""
import argparse
import datetime
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
import stack  # noqa: E402
from stack import log, REPO  # noqa: E402
from training_runs import Database, demo_t0, sql_str  # noqa: E402

EXAMPLE = REPO / 'examples' / 'detection-eval'
STREET = Path(__file__).resolve().parent / 'street'
PASSWORD = 'kitefin-demo'   # docs-media/seed.py
DETECTOR, ISP = 'kitefin/detector', 'kitefin/camera-isp'
PEOPLE = {
  'ines': ('Ines Marchetti', 'ines@kitefin.example'),
  'arjun': ('Arjun Sethuraman', 'arjun@kitefin.example'),
  'mira': ('Mira Kowalczyk', 'mira@kitefin.example'),
}

# name here: photo of the example
PHOTOS = {
  'crossing.jpg': 'outdoor/09.jpg',
  'taxis.jpg': 'outdoor/04.jpg',
  'boulevard-night.jpg': 'outdoor/10.jpg',
  'trail.jpg': 'outdoor/23.jpg',
  'bikes.jpg': 'outdoor/18.jpg',
}

# (the story's commit, its branch, what it changes, the message)
BATCHES = "'street', 'street-regions'"
COMMITS = [
  ('kd-1-2', 'main', {'model': 'fp32'}),
  ('int8-minmax', 'quant/int8', {'model': 'int8', 'quant_calibration': 'minmax', 'quant_per_channel': False, 'quant_keep_fp32': 'none'}),
]

SETS = [
  {'name': 'labels/road-users', 'user': 'mira', 'project': DETECTOR, 'color': '#32a467', 'others_can_edit': True,
   'description': 'People, bicycles and vehicles over 32×32 pixels. One box per object, also when it is partly hidden.'},
  {'name': 'review/missed', 'user': 'arjun', 'project': DETECTOR, 'color': '#ec9a3c', 'others_can_edit': False,
   'description': 'Where the detector misses people and vehicles: check these before a release.'},
  {'name': 'noise/flat-areas', 'user': 'ines', 'project': ISP, 'color': '#f5498b', 'others_can_edit': False,
   'description': 'Even areas, to measure noise.'},
  {'name': 'noise/texture', 'user': 'ines', 'project': ISP, 'color': '#68c1ee', 'others_can_edit': False,
   'description': 'Fine texture that denoising must keep.'},
]
# set => photo => (x, y, w, h), labels, description
BOXES = {
  'review/missed': [
    ('crossing.jpg', (352, 196, 160, 206), ['cyclist'], 'The int8 model misses this cyclist, and the release barely finds the bicycle.\nLook for one box on the person, one on the bicycle.'),
    ('crossing.jpg', (642, 84, 204, 222), ['pedestrians', 'sign'], 'Two people wait in front of the sign, and no model finds both.\nLook for one box each, that stops at their heads.'),
    ('trail.jpg', (846, 232, 150, 206), ['hiker', 'backpack'], 'Neither model finds this hiker.'),
    ('boulevard-night.jpg', (668, 452, 180, 184), ['parked cars', 'night'], 'Cars in a row, at night: the farthest ones are missed.'),
  ],
  'noise/flat-areas': [
    ('crossing.jpg', (846, 452, 160, 122), ['asphalt'], 'Even asphalt, in the sun.'),
    ('taxis.jpg', (560, 40, 260, 120), ['sky'], 'A smooth gradient: look for banding too.'),
    ('boulevard-night.jpg', (330, 620, 220, 130), ['asphalt', 'dark'], 'Dark and even: noise shows first here.'),
  ],
  'noise/texture': [
    ('crossing.jpg', (200, 20, 210, 120), ['leaves'], 'Fine leaves. Denoised too much, they turn into patches.'),
    ('trail.jpg', (60, 520, 260, 130), ['grass'], 'Dry grass: each blade should stay.'),
  ],
}


class Api:
  """A person's session"""
  def __init__(self, server: str, user: str):
    self.server, self.user = server.rstrip('/'), user
    self.http = requests.Session()
    self.http.trust_env = False
    r = self.http.post(f"{self.server}/api/v1/user/auth/", data={'username': user, 'password': PASSWORD}, timeout=60)
    if r.status_code != 200:
      raise SystemExit(f"ERROR: could not sign in as {user}: {r.status_code} {r.text[:200]}")

  def call(self, method: str, path: str, **kwargs):
    r = self.http.request(method, f"{self.server}/api/v1/{path}", timeout=120, **kwargs)
    if r.status_code >= 400:
      raise SystemExit(f"ERROR: {method} {path} as {self.user}: {r.status_code} {r.text[:400]}")
    return r.json() if r.content else None


def commit_sha(commit_id: str) -> str:
  return hashlib.sha1(f"{DETECTOR}:{commit_id}".encode()).hexdigest()


def cached_example(cache: Path) -> Path:
  """A copy of the example, with its photos, its calibration images and its models: they stay there"""
  folder = cache / 'detection-eval'
  shutil.copytree(EXAMPLE, folder, dirs_exist_ok=True, ignore=shutil.ignore_patterns('.venv', 'build', 'output', '__pycache__', 'models', '*.jpg'))
  subprocess.run([sys.executable, '-c', 'import sys; sys.path.insert(0, "qa"); from pathlib import Path; from fetch_inputs import ensure_inputs; ensure_inputs(Path("inputs"))'],
                 cwd=folder, check=True)
  return folder


def labels_of(example: Path, photo: str) -> list[dict]:
  """The example's labels of a photo, without crowds nor what is under 32x32 pixels, as boxes"""
  folder, name = photo.split('/')
  coco = json.loads((example / 'inputs' / 'slices' / folder / 'labels.json').read_text())
  image = next(i for i in coco['images'] if i['file_name'] == name)
  classes = {c['id']: c['name'] for c in coco['categories']}
  boxes = []
  for a in coco['annotations']:
    x, y, w, h = a['bbox']
    if a['image_id'] != image['id'] or a['iscrowd'] or w * h < 32 * 32:
      continue
    x, y = int(x), int(y)
    boxes.append({'region': {'x': x, 'y': y, 'w': min(round(w), image['width'] - x), 'h': min(round(h), image['height'] - y)},
                  'labels': [classes[a['category_id']]]})
  return boxes


def create_commits(args):
  """What the snapshot has: the people, the two commits and the demo facts"""
  import yaml
  http = requests.Session()
  http.trust_env = False
  story = {c['id']: c for c in yaml.safe_load((EXAMPLE / 'story.yaml').read_text())['commits']}
  for user, (name, email) in PEOPLE.items():
    r = http.post(f"{args.server}/api/v1/user/signup/", data={'user_name': user, 'password': PASSWORD, 'full_name': name, 'email': email}, timeout=60)
    if r.status_code not in (200, 409):
      raise SystemExit(f"ERROR: could not create {user}: {r.status_code} {r.text[:300]}")
  commits = [(DETECTOR, 'arjun', commit_sha(commit), branch, str(story[commit]['message']).strip(), days) for days, (commit, branch, _) in zip((3, 1), COMMITS)]
  commits.append((ISP, 'ines', hashlib.sha1(f"{ISP}:annotated-photos".encode()).hexdigest(), 'main', 'denoise: bilateral 7x7 on luma', 4))
  for project, user, sha, branch, message, days in commits:
    Api(args.server, user).call('POST', 'commit/', json={
      'project': project, 'project_root': project, 'commit_sha': sha, 'commit_branch': branch,
      'commit_committer_name': PEOPLE[user][0], 'commit_committer_email': PEOPLE[user][1],
      'commit_authored_datetime': (args.t0 - datetime.timedelta(days=days)).isoformat(), 'commit_parents': [], 'commit_message': message,
    })
  facts = args.storage / '.qaboard-demo' / 'demo.json'
  if not facts.exists():
    facts.parent.mkdir(parents=True, exist_ok=True)
    facts.write_text(json.dumps({
      't0': args.t0.isoformat(), 'base_url': args.server, 'storage': str(args.storage),
      'projects': {'detection-eval': {'id': DETECTOR, 'commits': {c: {'sha': commit_sha(c)} for c, _, _ in COMMITS}}, 'image-quality': {'id': ISP}},
    }, indent=2))


def qa(args, example: Path, *command: str, user: str = 'arjun', commit: tuple | None = None):
  """`qa` in a copy of demo/street/: as a person, or as the CI of a commit"""
  folder = args.cache / 'street-project'
  shutil.copytree(STREET, folder, dirs_exist_ok=True, ignore=shutil.ignore_patterns('__pycache__'))
  (folder / 'build').mkdir(exist_ok=True)
  (folder / 'build' / 'flags.json').write_text(json.dumps(commit[2] if commit else {}))
  (folder / 'build' / 'labels.json').write_text(json.dumps({name: labels_of(example, source) for name, source in PHOTOS.items()}))
  env = {k: v for k, v in os.environ.items() if not k.startswith(('GITHUB_', 'GIT_', 'CI', 'QA_', 'QABOARD_TOKEN'))}
  env.update({
    'QABOARD_URL': args.server, 'QA_USER': user, 'TZ': 'UTC', 'PYTHONUNBUFFERED': '1', 'QA_NO_CHECK_FOR_UPDATES': '1', 'QA_BATCH_RUNNER': 'local',
    'STREET_PHOTOS': str(args.storage / 'datasets'), 'STREET_STORAGE': str(args.storage), 'DETECTOR_EXAMPLE': str(example),
    'DETECTOR_MODELS_DIR': str(args.cache / 'models'), 'QABOARD_TOKEN': token(args, user),
  })
  if commit:
    env.update({'CI': 'true', 'GITHUB_SHA': commit_sha(commit[0]), 'GITHUB_REF': f"refs/heads/{commit[1]}"})
  subprocess.run([sys.executable, '-m', 'qaboard', *command], cwd=folder, env=env, check=True)


TOKEN_NAME = 'annotated-photos'
TOKENS: dict[str, str] = {}
def token(args, user: str) -> str:
  if user not in TOKENS:
    made = Api(args.server, user).call('POST', 'user/tokens', json={'name': TOKEN_NAME, 'scopes': ['read', 'ingest', 'act'], 'expires_in_days': 1})
    TOKENS[user] = made['token'] if isinstance(made['token'], str) else made['secret']
  return TOKENS[user]


def annotate(args, example: Path):
  """The sets and their boxes, through the API, each as who made them"""
  people = {user: Api(args.server, user) for user in PEOPLE}
  for s in SETS:
    api, project = people[s['user']], s['project']
    ids = {Path(i['path']).name: i['id'] for i in api.call('GET', 'inputs', params={'project': project, 'limit': 100, 'folder': str(args.storage / 'datasets' / 'street')})['inputs']}
    made = api.call('POST', 'annotation-sets', json={'project': project, **{k: v for k, v in s.items() if k not in ('user', 'project')}})
    if s['name'] == 'labels/road-users':
      boxes = [(photo, {**box, 'method': 'import'}) for photo, source in PHOTOS.items() for box in labels_of(example, source)]
    else:
      boxes = [(photo, {'region': dict(zip('xywh', rect)), 'labels': labels, 'description': description})
               for photo, rect, labels, description in BOXES[s['name']]]
    for photo, box in boxes:
      api.call('POST', f"inputs/{ids[photo]}/annotations", json={'set': made['id'], 'project': project, **box})
    log(f"  {s['name']}: {len(boxes)} boxes by {s['user']}", 'dim')


def save_collection(args):
  arjun = Api(args.server, 'arjun')
  members = []
  inputs = arjun.call('GET', 'inputs', params={'project': DETECTOR, 'limit': 100, 'folder': str(args.storage / 'datasets' / 'street')})['inputs']
  for i in sorted(inputs, key=lambda i: list(PHOTOS).index(Path(i['path']).name)):
    answer = arjun.call('GET', f"inputs/{i['id']}/annotations", params={'project': DETECTOR})
    missed = {s['id'] for s in answer['sets'] if s['name'] == 'review/missed'}
    for annotation in answer['annotations']:
      if annotation['set_id'] in missed:
        r = annotation['region']
        members.append({'input': i['id'], 'region': {**{k: r[k] for k in 'xywh'}, 'image_width': answer['image_width'], 'image_height': answer['image_height'], 'annotation': {'id': annotation['public_id']}}})
  arjun.call('POST', 'collections', json={
    'project': DETECTOR, 'name': 'street/missed', 'shared': True, 'inputs': members,
    'description': 'What the detector misses in whole photos, to check before a release.', 'notes': 'The regions of review/missed',
  })
  log(f"  collection street/missed: {len(members)} regions", 'dim')


def move_dates(db: Database, args):
  """Annotations and the collection made days before T0, not when this ran"""
  for name, days in (('labels/road-users', 8), ('noise/flat-areas', 6), ('noise/texture', 6), ('review/missed', 2)):
    when = sql_str((args.t0 - datetime.timedelta(days=days, hours=2)).astimezone(datetime.timezone.utc).replace(tzinfo=None).isoformat())
    db.sql(f"""
      UPDATE annotation_changes SET changed_at = {when} WHERE annotation_id IN (SELECT a.id FROM annotations a JOIN annotation_sets s ON a.set_id = s.id WHERE s.name = {sql_str(name)});
      UPDATE annotations SET created_at = {when}, updated_at = {when} WHERE set_id IN (SELECT id FROM annotation_sets WHERE name = {sql_str(name)});
      UPDATE annotation_sets SET created_at = {when}, updated_at = {when} WHERE name = {sql_str(name)};
    """)
  made, ran = (sql_str((args.t0 - datetime.timedelta(days=1, hours=h)).astimezone(datetime.timezone.utc).replace(tzinfo=None).isoformat()) for h in (20, 3))
  batches = f"""(SELECT b.id FROM batches b JOIN ci_commits c ON b.ci_commit_id = c.id WHERE c.project_id = {sql_str(DETECTOR)} AND b.label IN ({BATCHES}))"""
  inputs = f"(SELECT id FROM test_inputs WHERE database = {sql_str(str(args.storage / 'datasets'))})"
  db.sql(f"""
    UPDATE collection_versions SET created_at = {made} WHERE collection_id IN (SELECT id FROM collections WHERE name = 'street/missed');
    UPDATE collections SET created_at = {made}, updated_at = {made} WHERE name = 'street/missed';
    UPDATE outputs SET created_date = {ran}, queued_at = {ran}, started_at = {ran}, finished_at = {ran}, reported_at = NULL WHERE batch_id IN {batches};
    UPDATE batches SET created_date = {ran}, latest_output_datetime = {ran} WHERE id IN {batches};
    UPDATE input_projects SET first_run_at = {ran}, last_run_at = {ran} WHERE test_input_id IN {inputs};
  """)


def delete(db: Database, args):
  names = ', '.join(sql_str(s['name']) for s in SETS)
  # the runs' folders too: else runs created again are their second attempt
  runs = db.sql(f"""
    SELECT o.output_dir_override FROM outputs o JOIN batches b ON o.batch_id = b.id JOIN ci_commits c ON b.ci_commit_id = c.id
    WHERE c.project_id = {sql_str(DETECTOR)} AND b.label IN ({BATCHES})
  """)
  for run in filter(None, runs.splitlines()):
    batch = Path(run).parent.parent
    if batch.name in ('street', 'street-regions') and batch.parent.name == 'output' and args.storage in batch.parents:
      shutil.rmtree(batch, ignore_errors=True)
  folder = sql_str(str(args.storage / 'datasets'))
  db.sql(f"""
    DELETE FROM annotation_sets WHERE name IN ({names});
    DELETE FROM collections WHERE name = 'street/missed' AND project_id = {sql_str(DETECTOR)};
    DELETE FROM outputs o USING batches b, ci_commits c WHERE o.batch_id = b.id AND b.ci_commit_id = c.id AND c.project_id = {sql_str(DETECTOR)} AND b.label IN ({BATCHES});
    DELETE FROM batches b USING ci_commits c WHERE b.ci_commit_id = c.id AND c.project_id = {sql_str(DETECTOR)} AND b.label IN ({BATCHES});
    DELETE FROM test_inputs i WHERE database = {folder} AND NOT EXISTS (SELECT 1 FROM outputs o WHERE o.test_input_id = i.id);
    DELETE FROM tokens WHERE name = {sql_str(TOKEN_NAME)};
  """)
  shutil.rmtree(args.storage / 'datasets' / 'street', ignore_errors=True)


def create(args):
  db = Database(args.database_url)
  if db.sql("SELECT count(*) FROM annotation_sets WHERE name = 'labels/road-users'") != '0':
    if not args.force:
      log('The annotated photos are there', 'green')
      return
    delete(db, args)
  example = cached_example(args.cache)
  if args.create_commits:
    create_commits(args)
  photos = args.storage / 'datasets' / 'street'
  photos.mkdir(parents=True, exist_ok=True)
  for name, source in PHOTOS.items():
    shutil.copyfile(example / 'inputs' / 'slices' / source, photos / name)
  import qaboard
  for project, user in ((DETECTOR, 'arjun'), (ISP, 'ines')):
    qaboard.inputs.add([f"street/{name}" for name in PHOTOS], database=str(args.storage / 'datasets'), project=project, server=args.server, token=token(args, user))
  annotate(args, example)
  save_collection(args)
  for commit in COMMITS:
    qa(args, example, '--label', 'street', 'batch', 'street', commit=commit)
    qa(args, example, '--label', 'street-regions', 'batch', 'street-regions', commit=commit)
  move_dates(db, args)
  log('Created the annotated photos', 'green')


def main():
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument('command', choices=['create', 'delete'])
  parser.add_argument('--force', action='store_true', help='create: delete them first')
  parser.add_argument('--server', default=stack.server_url())
  parser.add_argument('--storage', type=Path, default=stack.results_root(), help="the server's storage folder ($QABOARD_DEMO_RESULTS)")
  parser.add_argument('--database-url', help="the server's PostgreSQL, when it isn't the demo stack's")
  parser.add_argument('--cache', type=Path, help='where the models and photos stay (default: <storage>/.qaboard-demo-runs/annotated-photos)')
  parser.add_argument('--t0', type=lambda v: datetime.datetime.fromisoformat(v.replace('Z', '+00:00')), help="default: the demo stack's (demo.json)")
  parser.add_argument('--create-commits', action='store_true', help='create the people and the commits (a server without the demo data)')
  args = parser.parse_args()
  args.server, args.storage = args.server.rstrip('/'), args.storage.resolve()
  args.cache = (args.cache or args.storage / '.qaboard-demo-runs' / 'annotated-photos').resolve()
  if args.command == 'delete':
    delete(Database(args.database_url), args)
  else:
    args.t0 = args.t0 or demo_t0()
    create(args)


if __name__ == '__main__':
  main()
