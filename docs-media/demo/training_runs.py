#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["qaboard"]
#
# [tool.uv.sources]
# qaboard = { path = "../..", editable = true }
# ///
"""
Trainings of the detector, logged with `qaboard.start_run()`, for the Runs page's shots (docs-media/shots/runs.spec.ts).

  uv run docs-media/demo/training_runs.py create           # on the restored demo stack, once: does nothing when they're there
  uv run docs-media/demo/training_runs.py create --force   # delete them first, then create them again
  uv run docs-media/demo/training_runs.py delete

**Simulated, not computed.** Every other result of the demo world comes from running its code
(examples/README.md). These trainings don't run: their curves come from a model of a training (`simulate()`: how
the loss falls and the mAP rises with the backbone, the learning rate and its schedule, seeded noise), because
training the detector for real would take hours of GPU per run, and the shots only need what a training looks like
on the page. Their numbers are made up: pages and alt texts say what they show, never these values as results of
the detector. The runs are real `start_run()` runs sent to the stack, like a training script would send them.

The backbone and mosaic trainings also log media at their validations: predictions on three validation photos of the
detector's slices, with their labels (examples/detection-eval/inputs/slices/*/labels.json), simulated like the
curves; the photos come from the inputs' mirror (inputs.lock.yaml) the first time. A histogram of the scores and a
table of AP per class too.

They go on commits of the detector's story (`sha1("kitefin/detector:<commit id>")`, like seed.py), as Arjun and
Mira, in experiments `detector/...` and `quant/...`. Their dates are T0's past, like the seeder's: the SDK's clock is
simulated while they're created (`SimulatedClock`), then the dates the backend stamped with its own clock are moved
to the simulated starts (SQL on the stack's database, as seed.py's `simulate_times()` does).

They aren't in the snapshot: CI restores it, then runs.spec.ts calls this before it captures. The same seed gives the
same runs, so two captures dedupe as unchanged.

Without the demo stack (to try the page on `tests/scripts/dev.py`), give the server, a token and the database:
  eval "$(uv run tests/scripts/dev.py env)"
  uv run docs-media/demo/training_runs.py create --server $QABOARD_URL --database-url postgresql://... \\
    --storage .dev/results --t0 2026-12-03T16:00Z --create-commits
"""
import os
import sys
import json
import math
import time
import random
import shutil
import hashlib
import argparse
import datetime
import tempfile
import subprocess
import contextlib
import urllib.request
from pathlib import Path
from dataclasses import dataclass, field

sys.path.insert(0, str(Path(__file__).resolve().parent))
import stack  # noqa: E402
from stack import log, REPO  # noqa: E402

UTC = datetime.timezone.utc
PROJECT = 'kitefin/detector'
EXAMPLE = REPO / 'examples' / 'detection-eval'
INPUT = 'train/k3-warehouse'
EXPERIMENTS = ('detector/', 'quant/')
SEED = 26


# ------------------------------------------------------------------------------------------------ the trainings

BACKBONES = {
  # final validation mAP at the best learning rate, AP on small objects, seconds per training step
  'mobilenet-v3': {'map': 0.402, 'ap_small': 0.171, 'step': 0.21, 'params_m': 3.1},
  'efficientnet-lite0': {'map': 0.431, 'ap_small': 0.196, 'step': 0.29, 'params_m': 4.4},
  'resnet18': {'map': 0.418, 'ap_small': 0.184, 'step': 0.33, 'params_m': 11.7},
}


@dataclass
class Training:
  experiment: str
  user: str
  commit: str           # the story's commit id
  start: str            # offset from T0: '-6d 14:20' (that day at 14:20 UTC), or '-3h'
  params: dict
  epochs: int = 24
  steps_per_epoch: int = 200
  diverges_at: int | None = None   # the epoch where the loss becomes NaN: the run fails there
  links: dict = field(default_factory=dict)
  samples: bool = False  # logs predictions on validation photos, a histogram of their scores and AP per class


def trainings() -> list[Training]:
  runs = []
  # Arjun's learning rate sweep, 3 seeds each, on main after the crowd boxes fix. lr=3e-3 seed 2 diverges.
  for i, (lr, seed) in enumerate((lr, seed) for lr in (3e-4, 1e-3, 3e-3) for seed in (0, 1, 2)):
    minutes = 13 * 60 + 5 + 40 * i   # one after the other, within Arjun's hours (examples/README.md)
    runs.append(Training('detector/lr-sweep', 'arjun', 'report-latency', f"-6d {minutes // 60}:{minutes % 60:02d}",
                         {'backbone': 'mobilenet-v3', 'lr': lr, 'seed': seed, 'batch_size': 64, 'warmup_epochs': 1},
                         diverges_at=7 if (lr == 3e-3 and seed == 2) else None))
  # Then a longer warmup at the high learning rate, which no longer diverges
  for warmup in (3, 5):
    runs.append(Training('detector/warmup', 'arjun', 'report-latency', f"-5d {14 + warmup // 2}:40",
                         {'backbone': 'mobilenet-v3', 'lr': 3e-3, 'seed': 2, 'batch_size': 64, 'warmup_epochs': warmup}))
  # The backbones at the best learning rate, on the latest main
  for i, backbone in enumerate(BACKBONES):
    runs.append(Training('detector/backbone', 'arjun', 'composites-doc', f"-2d {14 + i}:05",
                         {'backbone': backbone, 'lr': 1e-3, 'seed': 0, 'batch_size': 64, 'warmup_epochs': 1}, epochs=30,
                         links={'Model card': f"https://models.kitefin.example/detector/{backbone}-lr1e-3"}, samples=True))
  # Mira: more small objects with mosaic augmentation (her small-objects slice)
  for mosaic in (0.0, 0.5):
    runs.append(Training('detector/small-objects/mosaic', 'mira', 'composites-doc', f"-1d {9 + int(mosaic * 4)}:30",
                         {'backbone': 'efficientnet-lite0', 'lr': 1e-3, 'seed': 0, 'batch_size': 64, 'warmup_epochs': 1, 'mosaic': mosaic},
                         epochs=30, samples=True))
  # Quantization-aware training, fine-tuned from kd-1.3 on the int8 branch
  for calibration in ('minmax', 'percentile'):
    runs.append(Training('quant/qat-int8', 'arjun', 'entropy-calib', f"-9d {16 + (calibration == 'percentile')}:15",
                         {'backbone': 'mobilenet-v3', 'lr': 1e-4, 'seed': 0, 'batch_size': 64, 'warmup_epochs': 0, 'qat': calibration},
                         epochs=8))
  return runs


def checkpoint(path: Path, size: int):
  """A stand-in for the weights, of their size: pages show a checkpoint's name and size. Sparse: it takes no disk"""
  with open(path, 'wb') as f:
    f.truncate(size)


# ------------------------------------------------------------------------------------------------ logged media

# Validation photos of the detector's slices (examples/detection-eval: CC0 or public domain, see its LICENSES.md), with
# their labels. A few labels each, small ones included: the line of people in warehouse/06 is where small objects show.
SAMPLES = ('warehouse/11.jpg', 'outdoor/14.jpg', 'warehouse/06.jpg')
SAMPLE_WIDTH = 768
SAMPLES_EVERY = 3   # epochs: after the first one, then every 3, and the last
SMALL = 32 * 32     # COCO's small objects, in pixels of the original photo
CLASSES = ('person', 'car', 'truck', 'bicycle', 'backpack', 'bottle', 'chair', 'potted plant')


def sample_photos() -> list[dict]:
  """
  The photos and their labels, scaled to SAMPLE_WIDTH. The photos come from the mirror qa/fetch_inputs.py uses,
  checked by their SHA-256, and stay where it puts them (inputs/slices/, not committed).
  """
  import io
  import yaml  # qaboard's dependency
  from PIL import Image
  lock = yaml.safe_load((EXAMPLE / 'inputs.lock.yaml').read_text())
  mirror = os.environ.get('DETECTOR_MIRROR') or lock['mirror']
  photos = []
  for name in SAMPLES:
    path = EXAMPLE / 'inputs' / 'slices' / name
    sha256 = lock['photos'][f"slices/{name}"]['sha256']
    if not path.exists() or hashlib.sha256(path.read_bytes()).hexdigest() != sha256:
      # the mirror refuses Python's default User-Agent: the one of qa/fetch_inputs.py
      request = urllib.request.Request(f"{mirror.rstrip('/')}/{sha256}.jpg", headers={'User-Agent': 'QA-Board-docs-demo/1.0 (https://github.com/Samsung/qaboard)'})
      data = urllib.request.urlopen(request, timeout=60).read()
      if hashlib.sha256(data).hexdigest() != sha256:
        raise SystemExit(f"ERROR: {name} from {mirror}: not the photo of inputs.lock.yaml")
      path.write_bytes(data)
    labels = json.loads((path.parent / 'labels.json').read_text())
    image = next(i for i in labels['images'] if i['file_name'] == path.name)
    categories = {c['id']: c['name'] for c in labels['categories']}
    picture = Image.open(path).convert('RGB')
    scale = SAMPLE_WIDTH / picture.width
    picture = picture.resize((SAMPLE_WIDTH, round(picture.height * scale)), Image.LANCZOS)
    jpeg = io.BytesIO()
    picture.save(jpeg, format='JPEG', quality=85)
    boxes = [
      {'x': a['bbox'][0] * scale, 'y': a['bbox'][1] * scale, 'w': a['bbox'][2] * scale, 'h': a['bbox'][3] * scale,
       'label': categories[a['category_id']], 'small': a['bbox'][2] * a['bbox'][3] < SMALL}
      for a in labels['annotations'] if a['image_id'] == image['id']
    ]
    photos.append({'id': name.removesuffix('.jpg').replace('/', '-'), 'name': name, 'jpeg': jpeg.getvalue(),
                   'width': picture.width, 'height': picture.height, 'boxes': boxes})
  return photos


def recall(val_map: float, val_small: float) -> tuple[float, float]:
  """The share of labels found, large and small, at the epoch's mAP"""
  return min(0.96, 0.12 + 1.95 * val_map), min(0.9, 0.04 + 3.9 * val_small)


def predictions(photo: dict, index: int, val_map: float, val_small: float) -> list[dict]:
  """
  What the model finds on a photo at an epoch. Each label has its own luck for the whole training (seeded by the
  training and the label), so a box found stays found, and drifts into place as the mAP rises; the false detections
  of early epochs fade.
  """
  found, found_small = recall(val_map, val_small)
  quality = min(1.0, val_map / 0.45)
  spread = 0.22 * (1 - quality) + 0.035
  boxes = []
  for k, label in enumerate(photo['boxes']):
    luck = random.Random(f"{SEED}:{index}:{photo['id']}:{k}")
    u, dx, dy, dw, dh, noise, confusion = luck.random(), *(luck.gauss(0, 1) for _ in range(5)), luck.random()
    if u >= (found_small if label['small'] else found):
      continue
    w, h = label['w'] * math.exp(dw * spread * 0.8), label['h'] * math.exp(dh * spread * 0.8)
    x = label['x'] + label['w'] / 2 + dx * spread * label['w'] - w / 2
    y = label['y'] + label['h'] / 2 + dy * spread * label['h'] - h / 2
    name = label['label']
    if confusion < 0.3 * (1 - quality) ** 2:
      name = CLASSES[(CLASSES.index(name) + 1 + int(confusion * 1000)) % len(CLASSES)] if name in CLASSES else name
    score = 0.3 + 0.62 * quality * (1 - 0.5 * u) + 0.05 * noise
    boxes.append({'x': x, 'y': y, 'w': w, 'h': h, 'label': name, 'score': round(min(0.99, max(0.3, score)), 2), 'group': 'predictions'})
  for j in range(6):
    luck = random.Random(f"{SEED}:{index}:{photo['id']}:false:{j}")
    v, cx, cy, size, c = luck.random(), luck.random(), luck.random(), luck.uniform(0.04, 0.2), luck.choice(CLASSES)
    if v < 0.65 * (1 - quality) + 0.03:
      w, h = size * photo['width'], size * photo['width'] * luck.uniform(0.6, 1.8)
      boxes.append({'x': cx * (photo['width'] - w), 'y': cy * (photo['height'] - h), 'w': w, 'h': h, 'label': c,
                    'score': round(0.3 + 0.3 * v, 2), 'group': 'predictions'})
  return boxes


def logged_media(qb, photos: list[dict], index: int, val_map: float, val_small: float, rng: random.Random) -> dict:
  """What a validation logs besides its numbers: predictions on the photos, the scores' distribution, AP per class"""
  samples = [
    qb.Image(photo['jpeg'], caption=photo['name'], id=photo['id'], boxes=[
      *({k: v for k, v in label.items() if k != 'small'} | {'group': 'ground_truth'} for label in photo['boxes']),
      *predictions(photo, index, val_map, val_small),
    ])
    for photo in photos
  ]
  quality = min(1.0, val_map / 0.45)
  found, _ = recall(val_map, val_small)
  # the detector keeps boxes scored 0.3 and more: the same bins at every step, for the heatmap over steps
  scores = [rng.gauss(0.42 + 0.48 * quality, 0.11) for _ in range(int(900 * found))]
  scores += [rng.gauss(0.36, 0.06) for _ in range(int(500 * (1 - quality)) + 60)]
  scores += [rng.uniform(0.3, 0.95) for _ in range(120)]   # and a tail in between
  edges = [round(0.3 + 0.02 * i, 2) for i in range(36)]
  counts = [0] * (len(edges) - 1)
  for score in scores:
    if 0.3 <= score < 1:
      counts[min(int((score - 0.3) / 0.02), len(counts) - 1)] += 1
  # per class: harder classes lower, the same for the whole training
  hardness = random.Random(f"{SEED}:{index}:classes")
  rows = []
  for c in CLASSES:
    factor, small_factor = hardness.uniform(0.7, 1.25), hardness.uniform(0.5, 1.3)
    rows.append([c, round(min(0.95, val_map * factor), 3), round(min(0.9, val_small * small_factor), 3), int(hardness.uniform(80, 900))])
  return {
    'val/samples': samples,
    'val/scores': qb.Histogram(np_histogram=(counts, edges)),
    'val/per_class': qb.Table(columns=['class', 'AP', 'AP small', 'labels'], data=rows),
  }


def lr_at(t: Training, epoch_float: float) -> float:
  """Linear warmup, then cosine decay to zero"""
  lr, warmup = t.params['lr'], t.params.get('warmup_epochs', 0)
  if warmup and epoch_float < warmup:
    return lr * max(epoch_float, 0.02) / warmup
  span = max(t.epochs - warmup, 1)
  return lr * 0.5 * (1 + math.cos(math.pi * min(1.0, (epoch_float - warmup) / span)))


def simulate(t: Training, rng: random.Random):
  """
  Yields (step, values) like a training loop logs them: `train/loss` and `lr` every 10 steps, validation at the end of
  each epoch. A model, not a training: see the module's docstring.
  """
  backbone = BACKBONES[t.params['backbone']]
  lr = t.params['lr']
  qat = t.params.get('qat')
  # the best learning rate is 1e-3: farther, the training ends lower and converges slower or noisier
  distance = math.log10(lr / 1e-3)
  # too high a learning rate also ends lower: it bounces around the minimum
  final_map = backbone['map'] - 0.03 * distance ** 2 - 0.03 * max(distance, 0) + rng.gauss(0, 0.002)
  final_small = backbone['ap_small'] - 0.025 * distance ** 2 - 0.025 * max(distance, 0) + rng.gauss(0, 0.002)
  if 'mosaic' in t.params:
    final_small += 0.045 * t.params['mosaic']
    final_map += 0.004 * t.params['mosaic']
  if t.params.get('warmup_epochs', 0) >= 3:
    # a longer warmup at a high learning rate: as good as 1e-3, a bit better
    final_map += 0.03 * max(distance, 0) + 0.004
    final_small += 0.025 * max(distance, 0) + 0.003
  if qat:
    # fine-tuning a trained model: starts near the fp32 mAP (minus the int8 loss), recovers most of it
    final_map, final_small = 0.392 + (0.006 if qat == 'percentile' else 0), 0.163 + (0.007 if qat == 'percentile' else 0)
  tau = (1.6 if qat else 5.0) * (1e-3 / lr) ** 0.45   # epochs
  noise = 0.012 * max(1.0, lr / 1e-3) ** 1.5

  steps = t.epochs * t.steps_per_epoch
  for step in range(0, steps + 1, 10):
    epoch_float = step / t.steps_per_epoch
    progress = 1 - math.exp(-epoch_float / tau)
    if qat:
      train_loss = 0.94 - 0.05 * progress
    else:
      train_loss = 0.82 + 1.9 * math.exp(-epoch_float / (tau * 0.8)) - 0.06 * epoch_float / t.epochs
    train_loss *= 1 + rng.gauss(0, noise * 4)
    if t.diverges_at is not None and epoch_float > t.diverges_at - 1.5:
      # the loss spikes, then explodes
      blowup = epoch_float - (t.diverges_at - 1.5)
      train_loss *= math.exp(blowup * 1.2)
      if epoch_float >= t.diverges_at:
        yield step, {'train/loss': float('nan'), 'lr': lr_at(t, epoch_float)}
        return
    values = {'train/loss': round(train_loss, 4), 'lr': lr_at(t, epoch_float)}
    if step and step % t.steps_per_epoch == 0:
      epoch = step // t.steps_per_epoch
      progress = 1 - math.exp(-epoch / tau)
      start = 0.37 if qat else 0.0
      val_map = start + (final_map - start) * progress + rng.gauss(0, 0.004 * max(1.0, lr / 1e-3))
      val_small = (0.15 if qat else 0.0) + (final_small - (0.15 if qat else 0.0)) * progress + rng.gauss(0, 0.004)
      overfit = 0.004 * max(0, epoch - 0.7 * t.epochs) * (lr / 1e-3) ** 0.5
      val_loss = (0.97 if qat else 0.9) + (0.0 if qat else 1.7) * math.exp(-epoch / tau) - 0.06 * progress + overfit + rng.gauss(0, 0.008)
      values.update({'val/mAP': round(val_map, 4), 'val/mAP_small': round(val_small, 4), 'val/loss': round(val_loss, 4)})
    yield step, values


# ------------------------------------------------------------------------------------------------ simulated time

class SimulatedClock:
  """
  `time.time()` for the SDK while a run is created: starts at the run's simulated start, and moves by the training's
  step time at each step. Everything else (sleeps, timeouts) keeps the real clock.
  """
  def __init__(self):
    self.now = None
    self.real = time.time

  def __call__(self) -> float:
    return self.now if self.now is not None else self.real()

  @contextlib.contextmanager
  def at(self, start: float):
    self.now = start
    try:
      yield self
    finally:
      self.now = None

  def advance(self, seconds: float):
    self.now += seconds


def parse_start(offset: str, t0: datetime.datetime) -> datetime.datetime:
  """'-6d 14:20': 6 days before T0, at 14:20 UTC; '-3h': 3 hours before T0"""
  if offset.endswith('h'):
    return t0 + datetime.timedelta(hours=float(offset[:-1]))
  days, hour = offset.split()
  h, m = hour.split(':')
  return (t0 + datetime.timedelta(days=int(days.rstrip('d')))).replace(hour=int(h), minute=int(m), second=0, microsecond=0)


# ------------------------------------------------------------------------------------------------ the stack

def commit_sha(commit_id: str) -> str:
  return hashlib.sha1(f"{PROJECT}:{commit_id}".encode()).hexdigest()


class Database:
  """The stack's PostgreSQL: the demo stack's container, else a URL (tests/scripts/dev.py)"""
  def __init__(self, url: str | None):
    self.url = url

  def sql(self, query: str) -> str:
    if not self.url:
      return stack.psql(query)
    r = subprocess.run(['psql', self.url, '-v', 'ON_ERROR_STOP=1', '-q', '-A', '-t', '-c', query], capture_output=True, text=True)
    if r.returncode:
      raise SystemExit(f"ERROR: psql: {r.stderr}")
    return r.stdout.strip()


def sql_str(value) -> str:
  return "'" + str(value).replace("'", "''") + "'"


EXPERIMENT_FILTER = ' OR '.join(f"regexp_replace(b.label, '^@[^|]*\\| ', '') LIKE {sql_str(prefix + '%')}" for prefix in EXPERIMENTS)


def existing(db: Database) -> int:
  return int(db.sql(f"""
    SELECT count(*) FROM outputs o JOIN batches b ON o.batch_id = b.id JOIN ci_commits c ON b.ci_commit_id = c.id
    WHERE c.project_id = {sql_str(PROJECT)} AND ({EXPERIMENT_FILTER}) AND (b.data ? 'sdk')
  """) or 0)


def delete(db: Database):
  """Deletes the trainings' batches, their runs and their folders, and the Runs page they gave the project"""
  rows = db.sql(f"""
    SELECT o.output_dir_override FROM outputs o JOIN batches b ON o.batch_id = b.id JOIN ci_commits c ON b.ci_commit_id = c.id
    WHERE c.project_id = {sql_str(PROJECT)} AND ({EXPERIMENT_FILTER}) AND (b.data ? 'sdk')
  """)
  for folder in filter(None, rows.splitlines()):
    # the run's folder, with its other attempts (<input>_attempt2...), then its batch's when that's empty
    run_folder = Path(folder).parent
    if run_folder.is_dir() and run_folder.parent.parent.name == 'output':
      shutil.rmtree(run_folder, ignore_errors=True)
      with contextlib.suppress(OSError):
        run_folder.parent.rmdir()
  db.sql(f"""
    DELETE FROM outputs o USING batches b, ci_commits c
    WHERE o.batch_id = b.id AND b.ci_commit_id = c.id AND c.project_id = {sql_str(PROJECT)} AND ({EXPERIMENT_FILTER}) AND (b.data ? 'sdk');
    DELETE FROM batches b USING ci_commits c
    WHERE b.ci_commit_id = c.id AND c.project_id = {sql_str(PROJECT)} AND ({EXPERIMENT_FILTER}) AND (b.data ? 'sdk');
    UPDATE projects SET data = data - 'has_runs_from_code' WHERE id = {sql_str(PROJECT)} AND NOT EXISTS (
      SELECT 1 FROM batches b JOIN ci_commits c ON b.ci_commit_id = c.id WHERE c.project_id = {sql_str(PROJECT)} AND (b.data ? 'sdk'));
  """)


def create_commits(server: str, token: str, t0: datetime.datetime):
  """On a server without the demo data (tests/scripts/dev.py): the story's commits the trainings use, like seed.py creates them"""
  import yaml  # qaboard's dependency
  story = yaml.safe_load((EXAMPLE / 'story.yaml').read_text())
  people = {'arjun': ('Arjun Sethuraman', 'arjun@kitefin.example'), 'mira': ('Mira Kowalczyk', 'mira@kitefin.example')}
  wanted = {t.commit for t in trainings()}
  for c in story['commits']:
    if c['id'] not in wanted:
      continue
    name, email = people.get(c['author'], people['arjun'])
    body = {
      'project': PROJECT, 'project_root': PROJECT, 'commit_sha': commit_sha(c['id']), 'commit_branch': c['branch'],
      'commit_committer_name': name, 'commit_committer_email': email,
      'commit_authored_datetime': parse_start(c['at'], t0).isoformat(), 'commit_parents': [],
      'commit_message': str(c['message']).strip(),
    }
    request = urllib.request.Request(f"{server}/api/v1/commit/", data=json.dumps(body).encode(), method='POST',
                                     headers={'Content-Type': 'application/json', 'Authorization': f"Bearer {token}"})
    urllib.request.urlopen(request, timeout=60).read()


def workspace(results: Path) -> Path:
  """A folder with the detector's qaboard.yaml (its project, metrics, storage), where the trainings start"""
  folder = Path(tempfile.mkdtemp(prefix='kitefin-detector-training-'))
  (folder / 'qa').mkdir()
  config = (EXAMPLE / 'qaboard.yaml').read_text()
  config += f"\nstorage:\n  linux: {results}\n"
  (folder / 'qaboard.yaml').write_text(config)
  for name in ('metrics.yaml', 'batches.yaml'):
    (folder / 'qa' / name).write_text((EXAMPLE / 'qa' / name).read_text())
  return folder


def create(args):
  db = Database(args.database_url)
  if existing(db):
    if not args.force:
      log(f"{PROJECT}: the trainings are there ({existing(db)} runs)", 'green')
      return
    delete(db)
  t0 = args.t0 or demo_t0()
  if args.create_commits:
    create_commits(args.server, os.environ['QABOARD_TOKEN'], t0)
  log(f"{PROJECT}: {len(trainings())} simulated trainings, T0 {t0:%Y-%m-%d %H:%M}", 'blue')
  # `qa` reads who runs once per process: one process per person
  for user in dict.fromkeys(t.user for t in trainings()):
    command = [sys.executable, __file__, 'create-as', user, '--server', args.server, '--t0', t0.isoformat()]
    command += [*(['--storage', str(args.storage)] if args.storage else []), *(['--database-url', args.database_url] if args.database_url else [])]
    subprocess.run(command, check=True, env={**os.environ, 'QA_USER': user})
  # the Runs page hides the CI's runs by default: the shots would show none
  not_local = db.sql(f"""
    SELECT string_agg(DISTINCT b.label || ': ' || coalesce(b.origin, 'none'), ', ') FROM batches b JOIN ci_commits c ON b.ci_commit_id = c.id
    WHERE c.project_id = {sql_str(PROJECT)} AND ({EXPERIMENT_FILTER}) AND (b.data ? 'sdk') AND b.origin IS DISTINCT FROM 'local'
  """)
  if not_local:
    raise SystemExit(f"ERROR: trainings that aren't local runs (origin), hidden on the Runs page: {not_local}")
  created = existing(db)
  if created < len(trainings()):
    raise SystemExit(f"ERROR: {PROJECT}: {created} runs for {len(trainings())} trainings (refused by the server?)")
  log(f"{PROJECT}: created {created} runs", 'green')


def create_as(args):
  """The trainings of one person, in this process"""
  db = Database(args.database_url)
  t0 = args.t0
  clock = SimulatedClock()
  real_time = time.time
  folder = workspace(args.storage or stack.results_root())
  photos = sample_photos() if any(t.samples and t.user == args.user for t in trainings()) else []
  os.environ.update({'QABOARD_URL': args.server, 'QA_USER': args.user, 'QA_BATCH_RUNNER': 'local', 'QA_NO_CHECK_FOR_UPDATES': '1', 'TZ': 'UTC'})
  # people's trainings, not the CI's: qa would send them with origin "ci" (`run_context()` in qaboard/config.py: CI,
  # GIT_COMMIT or a CI provider's variable), which the Runs page hides by default. GitHub Actions sets CI and GITHUB_*
  ci = ('CI', 'GIT_COMMIT', 'GITLAB_CI', 'JENKINS_URL', 'TF_BUILD', 'BUILDKITE', 'CIRCLECI', 'TEAMCITY_VERSION',
        'BITBUCKET_BUILD_NUMBER', 'DRONE', 'TRAVIS')
  for name in [*ci, 'QA_LABEL', 'QA_PROJECT', 'QABOARD_TUNING', *(n for n in os.environ if n.startswith('GITHUB_'))]:
    os.environ.pop(name, None)
  os.chdir(folder)
  # runs record their script's name: the trainings' is train.py, not this file
  (folder / 'train.py').write_text('# The detector\'s training (simulated: docs-media/demo/training_runs.py)\n')
  sys.argv[0] = str(folder / 'train.py')
  import qaboard as qb

  # the same noise for each training whoever runs first: seeded by its place in the list
  started = []
  for index, t in enumerate(trainings()):
    if t.user != args.user:
      continue
    rng = random.Random(SEED * 1000 + index)
    start = parse_start(t.start, t0)
    time.time = clock
    try:
      with clock.at(start.timestamp()):
        configs = [t.params['backbone'], {k: v for k, v in t.params.items() if k != 'backbone'}]
        failed = False
        try:
          with qb.start_run(input=INPUT, configs=configs, experiment=t.experiment, commit=commit_sha(t.commit)) as run:
            step_time = BACKBONES[t.params['backbone']]['step'] * (1.25 if t.params.get('qat') else 1)
            # fp32 weights: 4 bytes per parameter
            size = int(BACKBONES[t.params['backbone']]['params_m'] * 4e6)
            best = None
            for step, values in simulate(t, rng):
              clock.advance(10 * step_time + (25 if 'val/mAP' in values else 0))   # 10 steps, then the validation
              run.log(values, step=step)
              epoch = step // t.steps_per_epoch
              if t.samples and 'val/mAP' in values and (epoch % SAMPLES_EVERY == 1 or epoch == t.epochs):
                run.log(logged_media(qb, photos, index, values['val/mAP'], values['val/mAP_small'], random.Random(f"{SEED}:{index}:{step}")), step=step)
              if math.isnan(values['train/loss']):
                raise FloatingPointError(f"train/loss is NaN at step {step} (epoch {step // t.steps_per_epoch}): lower the learning rate or warm up longer")
              if 'val/mAP' in values and (best is None or values['val/mAP'] > best['val/mAP']):
                best = values
                checkpoints = run.output_dir / 'checkpoints'
                checkpoints.mkdir(exist_ok=True)
                checkpoint(checkpoints / 'best.pt', size)
            checkpoint(run.output_dir / 'checkpoints' / 'last.pt', size)
            run.log_metrics({'map': best['val/mAP'], 'ap_small': best['val/mAP_small']})
            for text, url in t.links.items():
              run.log_link(text, url)
        except FloatingPointError:
          failed = True
        end = clock()
    finally:
      time.time = real_time
    started.append((t, start, end, failed))
    log(f"  {t.experiment} {t.user} {t.params}{' (diverged)' if failed else ''}", 'dim')
  simulate_dates(db, t0, started)
  os.chdir(REPO)
  shutil.rmtree(folder, ignore_errors=True)


def simulate_dates(db: Database, t0: datetime.datetime, started):
  """
  The backend stamped the runs and their batches with its clock: move what is after T0 to the simulated starts, and
  the batches' and commits' latest output dates to the simulated ends.
  """
  t0_sql = sql_str(t0.astimezone(UTC).replace(tzinfo=None).isoformat())
  for t, start, end, _ in started:
    s = sql_str(start.astimezone(UTC).replace(tzinfo=None).isoformat())
    e = sql_str(datetime.datetime.fromtimestamp(end, UTC).replace(tzinfo=None).isoformat())
    configurations = json.dumps([t.params['backbone'], {k: v for k, v in t.params.items() if k != 'backbone'}])
    db.sql(f"""
      UPDATE outputs o SET created_date = {s}, queued_at = CASE WHEN o.queued_at IS NULL THEN NULL ELSE {s}::timestamp END,
        started_at = CASE WHEN o.started_at IS NULL THEN NULL ELSE {s}::timestamp END,
        finished_at = CASE WHEN o.finished_at IS NULL THEN NULL ELSE {e}::timestamp END,
        reported_at = CASE WHEN o.reported_at IS NULL THEN NULL ELSE {e}::timestamp END
      FROM batches b, ci_commits c
      WHERE o.batch_id = b.id AND b.ci_commit_id = c.id AND c.project_id = {sql_str(PROJECT)} AND c.hexsha = {sql_str(commit_sha(t.commit))}
        AND regexp_replace(b.label, '^@[^|]*\\| ', '') = {sql_str(t.experiment)} AND o.created_date > {t0_sql}
        AND o.configurations @> {sql_str(configurations)}::jsonb AND {sql_str(configurations)}::jsonb @> o.configurations;
    """)
  db.sql(f"""
    UPDATE batches b SET created_date = sub.first, latest_output_datetime = sub.latest
    FROM (SELECT batch_id, min(created_date) AS first, max(coalesce(finished_at, created_date)) AS latest FROM outputs GROUP BY batch_id) sub, ci_commits c
    WHERE sub.batch_id = b.id AND b.ci_commit_id = c.id AND c.project_id = {sql_str(PROJECT)} AND ({EXPERIMENT_FILTER}) AND b.created_date > {t0_sql};
    UPDATE ci_commits c SET latest_output_datetime = sub.latest
    FROM (SELECT ci_commit_id, max(latest_output_datetime) AS latest FROM batches GROUP BY ci_commit_id) sub
    WHERE sub.ci_commit_id = c.id AND c.project_id = {sql_str(PROJECT)} AND c.latest_output_datetime > {t0_sql};
  """)


def demo_t0() -> datetime.datetime:
  demo = json.loads((stack.demo_dir() / 'demo.json').read_text())
  return datetime.datetime.fromisoformat(demo['t0'].replace('Z', '+00:00'))


def main():
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument('command', choices=['create', 'delete', 'create-as'])
  parser.add_argument('user', nargs='?', help=argparse.SUPPRESS)
  parser.add_argument('--force', action='store_true', help='create: delete the trainings first')
  parser.add_argument('--server', default=stack.server_url())
  parser.add_argument('--storage', type=Path, help="the server's storage folder, when it isn't the demo stack's ($QABOARD_DEMO_RESULTS)")
  parser.add_argument('--database-url', help="the server's PostgreSQL, when it isn't the demo stack's")
  parser.add_argument('--t0', type=lambda v: datetime.datetime.fromisoformat(v.replace('Z', '+00:00')),
                      help="default: the demo stack's (demo.json)")
  parser.add_argument('--create-commits', action='store_true', help="create the commits the trainings use (a server without the demo data)")
  args = parser.parse_args()
  if args.command == 'delete':
    delete(Database(args.database_url))
  elif args.command == 'create-as':
    create_as(args)
  else:
    create(args)


if __name__ == '__main__':
  main()
