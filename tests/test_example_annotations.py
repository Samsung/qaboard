"""examples/annotations, the project the docs send people to: its commands without a server, and that its files agree"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

from qaboard.annotations import from_coco

EXAMPLE = Path(__file__).resolve().parent.parent / 'examples' / 'annotations'


class TestExampleAnnotations(unittest.TestCase):
  @classmethod
  def setUpClass(cls):
    cls.folder = Path(tempfile.mkdtemp(prefix='qa-annotations-'))
    cls.root = cls.folder / 'annotations'  # a copy: its runs stay out of the checkout
    shutil.copytree(EXAMPLE, cls.root, ignore=shutil.ignore_patterns('output'))

  @classmethod
  def tearDownClass(cls):
    shutil.rmtree(cls.folder, ignore_errors=True)

  def metrics(self, annotations=None, photo='street/crossing.jpg'):
    env = {k: v for k, v in os.environ.items() if not k.startswith(('QA_', 'QABOARD_', 'CI'))}
    env['QABOARD_IGNORE_SITE'] = '1'
    given = [] if annotations is None else ['--annotations', json.dumps(annotations)]
    process = subprocess.run([sys.executable, '-c', 'from qaboard.qa import main; main()', '--offline', *given, 'run', '--input', photo],
                             cwd=self.root, env=env, capture_output=True, encoding='utf-8', timeout=120)
    self.assertEqual(process.returncode, 0, process.stderr)
    return json.loads(process.stdout.strip().splitlines()[-1])

  def labels(self, file):
    return {Path(path).relative_to(self.root / 'photos').as_posix(): [
              {'labels': [a['label']], 'region': {'type': 'bbox', **{key: a[key] for key in 'xywh'}}} for a in annotations
            ] for path, annotations in from_coco(self.root / 'labels' / file, images=self.root / 'photos')}

  def boxes(self):
    [line] = [json.loads(path.read_text()) for path in self.root.glob('output/**/street-crossing/media.jsonl')]
    return line['boxes']

  def test_a_photo_against_its_annotations(self):
    metrics = self.metrics(self.labels('road-users.json')['street/crossing.jpg'])
    self.assertEqual((metrics['found'], metrics['missed'], metrics['false_alarms']), (2, 1, 0))
    self.assertEqual([(b['group'], b['label']) for b in self.boxes()], [('found', 'object'), ('found', 'object'), ('missed', 'person')])

  def test_a_region(self):
    road = self.labels('flat-areas.json')['street/crossing.jpg'][0]
    self.assertEqual(self.metrics({'annotation': road}).keys() & {'noise', 'found'}, {'noise'})

  def test_without_annotations(self):
    metrics = self.metrics()
    self.assertEqual((metrics['found'], 'missed' in metrics), (2, False))

  def test_the_readme_imports_the_sets_of_the_batches(self):
    batches = yaml.safe_load((EXAMPLE / 'qa' / 'batches.yaml').read_text())
    imported = dict(re.findall(r'^qa annotations import (\S+) (\S+) --images photos$', (EXAMPLE / 'README.md').read_text(), re.M))
    self.assertEqual({batch['annotations']['sets'] for batch in batches.values() if 'annotations' in batch}, set(imported))
    photos = {path.relative_to(EXAMPLE / 'photos').as_posix() for path in EXAMPLE.glob('photos/street/*.jpg')}
    for file in imported.values():
      labels = self.labels(Path(file).name)
      self.assertEqual(set(labels), photos, "every photo is in the file, and there")
      self.assertTrue(all(labels.values()), file)


if __name__ == '__main__':
  unittest.main()
