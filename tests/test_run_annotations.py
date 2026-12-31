"""The annotations that batches give their runs: qaboard/run_annotations.py"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

from qaboard import run_annotations
from qaboard.input_collections import RESOLVED_COLLECTIONS_ENV
from qaboard.iterators import BatchError, iter_inputs, iter_runs
from qaboard.run import RunContext
from qaboard.run_annotations import annotations_change, as_option, asked_by, asking_annotations_with, change_words, from_option, of_gone_annotations, of_other_questions, of_redone, same_as, told
from tests.environment import outside_ci

ROOT = Path(__file__).resolve().parent.parent
BOX = {'type': 'bbox', 'x': 1, 'y': 2, 'w': 30, 'h': 40}
SETS = {1: {'id': 1, 'name': 'labels/cars', 'public_id': 'uri77krxte74puod', 'visibility': 'project'}, 2: {'id': 2, 'name': 'mine', 'visibility': 'personal'}}
AT = '2027-09-01T10:00:00Z'


def annotation(id, path, database, label='car', set_id=1, version=1, **region):
  return {'id': id, 'public_id': f'{id:016d}', 'set_id': set_id, 'input_id': path, 'labels': [label], 'description': '', 'color': None, 'attributes': None, 'version': version,
          'region': {**BOX, 'image_width': 100, 'image_height': 90, **region}, 'database': database}


class Annotations:
  """Answers POST /annotations/find"""
  def __init__(self, *annotations):
    self.annotations, self.asked = list(annotations), []

  def __call__(self, body):
    self.asked.append(body)
    names = {'labels/old', *(s['name'] for s in SETS.values())}
    # names with a date (labels/cars@2027-09-01): it's as it is now
    asked = body.get('sets') or []
    body = {**body, 'sets': [name.partition('@')[0] for name in asked]}
    # like the server: a file is the same however its path is split
    whole = lambda i: os.path.normpath(os.path.join(i['database'], i['path']))
    files = {whole(i) for i in body['inputs']}
    found = [f for f in self.annotations if (not body.get('sets') or {SETS[f['set_id']]['name'], *(['labels/old'] if f['set_id'] == 1 else [])} & set(body['sets'])) and (not body.get('labels') or set(f['labels']) & set(body['labels']))
             and whole({'database': f['database'], 'path': f['input_id']}) in files]
    return {'annotations': found, 'sets': list(SETS.values()), 'next': None, 'at': AT, 'renamed': {n: 'labels/cars' for n in asked if n.partition('@')[0] == 'labels/old'}, 'missing': [n for n in asked if n.partition('@')[0] not in names],
            'inputs': [{'id': f['input_id'], 'database': f['database'], 'path': f['input_id']} for f in found]}


class TestBatches(unittest.TestCase):
  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    self.database = Path(tmp.name).resolve()
    for name in 'abc':
      (self.database / f'{name}.png').write_text(name)
    (self.database / 'main.py').write_text('def run(context): return {}\n')
    self.config = {'project': {'name': 'group/repo', 'entrypoint': str(self.database / 'main.py')}}
    parts = self.database.parts
    self.server = Annotations(
      annotation(1, 'a.png', str(self.database)), annotation(2, 'a.png', str(self.database), label='van', x=50),
      # the same file, as a run of an absolute path named it
      annotation(3, '/'.join([*parts[1:], 'b.png']), '/'),
      annotation(4, 'a.png', str(self.database), set_id=2, x=9))

  def runs(self, definition, **config):
    file = self.database / 'batches.yaml'
    file.write_text(json.dumps({'street': definition}))
    with asking_annotations_with(self.server):
      return list(iter_inputs(['street'], [file], self.database, [], 'linux', {'type': 'local'}, {**self.config, **config}, {'type': 'default'}))

  def given(self, definition):
    """As in `qa batch`, that asks the server"""
    token = run_annotations.asking.set(None)
    self.addCleanup(run_annotations.asking.reset, token)
    file = self.database / 'batches.yaml'
    file.write_text(json.dumps({'street': definition}))
    call = lambda doing, path, method, json, project, **_: (self.server({**json, 'project': project}), 'http://server')
    with mock.patch('qaboard.annotations._call', side_effect=call):
      return list(iter_inputs(['street'], [file], self.database, [], 'linux', {'type': 'local'}, self.config, {'type': 'default'}))

  INPUTS = ['a.png', 'b.png', 'c.png']

  def test_every_input_runs_with_its_own(self):
    runs = self.given({'inputs': self.INPUTS, 'annotations': {'sets': 'labels/cars', 'labels': ['car']}})
    self.assertEqual([r.input for r in runs], self.INPUTS)
    self.assertEqual([[a['id'] for a in r.annotations] for r in runs], [['0000000000000001'], ['0000000000000003'], []])
    self.assertEqual([r.annotation for r in runs], [None] * 3)
    self.assertEqual(runs[0].annotations, [{'id': '0000000000000001', 'set': 'labels/cars', 'set_id': 'uri77krxte74puod', 'labels': ['car'], 'version': 1, 'region': {**BOX, 'image_width': 100, 'image_height': 90}}])
    self.assertEqual(runs[0].extra_parameters, {'input_annotations': {'sets': ['labels/cars'], 'labels': ['car']}})
    # one request for the batch
    self.assertEqual(len(self.server.asked), 1)
    # where they come from, said once and not in what tells whether they changed
    used = told(None, runs[0].annotations, runs[0].annotations_at)
    self.assertEqual((used['annotations_used']['sets'], used['annotations_used']['at'], 'set_id' in used['annotations'][0]), (['uri77krxte74puod'], AT, False))
    self.assertEqual(used['annotations_used']['digest'], told(None, runs[0].annotations)['annotations_used']['digest'])

  def test_a_search_keeps_the_annotations_it_started_with(self):
    batch = {'inputs': self.INPUTS, 'annotations': {'sets': 'labels/cars'}}
    with mock.patch.dict(os.environ, {run_annotations.KEPT_ENV: str(self.database / 'kept')}):
      first = [r.annotations for r in self.given(batch)]
      self.server.annotations.pop(0)
      self.assertEqual([r.annotations for r in self.given(batch)], first)
      self.assertEqual(len(self.server.asked), 1)
      # another question isn't answered by it
      self.assertEqual([len(r.annotations) for r in self.given({**batch, 'annotations': {'sets': 'labels/cars', 'labels': ['car']}})], [0, 1, 0])
      self.assertEqual([p.suffix for p in (self.database / 'kept').iterdir()], ['.json'] * 2)
    self.assertNotEqual([r.annotations for r in self.given(batch)], first)

  def test_a_run_per_annotation(self):
    runs = self.given({'inputs': self.INPUTS, 'annotations': {'sets': 'labels/cars'}, 'one_run_per': 'annotation'})
    self.assertEqual([(r.input, r.annotation['labels'], r.extra_parameters['input_region']['x']) for r in runs], [('a.png', ['car'], 1), ('a.png', ['van'], 50), ('b.png', ['car'], 1)])
    # the others of the input too
    self.assertEqual([len(r.annotations) for r in runs], [2, 2, 1])
    self.assertEqual(runs[0].extra_parameters, {'input_region': {**BOX, 'annotation': '0000000000000001'}, 'input_annotations': {'sets': ['labels/cars']}})
    # that says which one, not the project's settings
    self.assertEqual((runs[0].params, runs[0].configs, runs[0].annotation['region']['x']), ({}, [], 1))

  def test_two_annotations_at_the_same_place(self):
    self.server.annotations = [annotation(1, 'a.png', str(self.database)), annotation(2, 'a.png', str(self.database), label='van')]
    runs = self.given({'inputs': ['a.png'], 'annotations': {'sets': 'labels/cars'}, 'one_run_per': 'annotation'})
    self.assertEqual([r.annotation['labels'] for r in runs], [['car'], ['van']])
    self.assertNotEqual(runs[0].extra_parameters, runs[1].extra_parameters)
    # done again, each is about its own
    specs = [{'input_path': 'a.png', 'database': str(self.database), 'extra_parameters': r.extra_parameters, 'annotations': told(r.annotation, r.annotations)['annotations'][::-1]} for r in runs]
    self.assertEqual([r.annotation['labels'] for r in iter_runs(specs, 'default', 'linux', {'type': 'local'})], [['car'], ['van']])

  def test_personal_sets_only_by_their_name(self):
    self.given({'inputs': ['a.png'], 'annotations': {'sets': ['labels/cars', 'mine']}})
    # the server chooses, as it knows all the sets (choose_sets in backend/inputs/annotations.py)
    self.assertEqual((self.server.asked[0]['personal_sets'], self.server.asked[0]['sets']), ('named', ['labels/cars', 'mine']))

  def test_matrix_and_configurations(self):
    runs = self.given({'inputs': ['a.png'], 'annotations': {'sets': 'labels/cars', 'labels': 'van'}, 'matrix': {'configurations': ['x', 'y']}})
    self.assertEqual([(r.configurations, [a['labels'] for a in r.annotations]) for r in runs], [(['x'], [['van']]), (['y'], [['van']])])
    self.assertEqual(len(self.server.asked), 1)
    self.assertEqual(len(self.server.asked[0]['inputs']), 1)

  def test_mistakes(self):
    for definition, says in (
      ({'annotations': 'labels/cars'}, 'annotations: {sets: labels/cars'), ({'annotations': None}, 'annotations: {sets'), ({'annotations': {'set': 'x'}}, 'unknown settings in `annotations`: set'),
      ({'annotations': {'sets': 'labels/cars', 'labels': [2024]}}, 'in quotes'), ({'annotations': {'sets': 'labels/cars', 'labels': []}}, 'not a name'), ({'annotations': {'sets': None}}, 'empty `sets`'),
      ({'one_run_per': 'frame'}, 'it is input or annotation'), ({'one_run_per': 'annotation'}, 'say which ones'), ({'annotations': {'sets': 'labels/cars'}, 'one_per_run': 'annotation'}, 'has `one_per_run`: write `one_run_per`'),
      ({'annotation': {'sets': 'labels/cars'}}, 'write `annotations`'), ({'annotations': {}}, 'without `sets`'), ({'annotations': {'labels': 'car'}}, 'without `sets`'), ({'annotations': {'sets': 'labels/bikes'}}, "No set of annotations 'labels/bikes'"),
    ):
      with self.subTest(definition), self.assertRaises(BatchError) as raised:
        with mock.patch('qaboard.annotations._no_such_set', side_effect=lambda missing, *_: __import__('qaboard').input_collections.CollectionNotFound(f"No set of annotations {missing[0]!r}")):
          self.given({'inputs': self.INPUTS, **definition})
      self.assertIn(says, raised.exception.message)
      self.assertIn('batches.yaml', raised.exception.message)
    self.assertIsNone(asked_by({'inputs': []}, 'b'))

  def test_says_when_there_are_none(self):
    with mock.patch('qaboard.ui.warning') as warning:
      self.assertEqual(self.given({'inputs': ['c.png'], 'annotations': {'sets': 'labels/cars', 'labels': 'car'}, 'one_run_per': 'annotation'}), [])
      self.assertIn('no annotations labeled car from labels/cars on its 1 input: no runs', warning.call_args.args[0])
      self.assertEqual(len(self.given({'inputs': ['c.png'], 'annotations': {'sets': 'labels/cars'}})), 1)
      self.assertEqual(warning.call_count, 2)

  def test_says_what_is_unused(self):
    """A typo in one of several names, or labels"""
    def said(definition):
      with mock.patch('qaboard.ui.warning') as warning:
        self.given({'inputs': self.INPUTS, 'annotations': definition})
      return [call.args[0] for call in warning.call_args_list]
    self.assertEqual(said({'sets': ['labels/cars', 'mine'], 'labels': ['car', 'van']}), [])
    self.assertEqual(said({'sets': ['labels/cars'], 'labels': ['car', 'vna', 'bus']}), ['The batch "street" asks for the labels vna, bus: no annotation of its inputs has them.'])
    del self.server.annotations[3]
    self.assertEqual(said({'sets': ['labels/cars', 'mine']}), ['The batch "street" uses mine: nothing there on its inputs.'])
    # by the name it had
    self.assertEqual(said({'sets': 'labels/old'}), [])
    with mock.patch.dict(SETS[1], archived=True):
      self.assertEqual(said({'sets': 'labels/cars'}), ['The batch "street" uses labels/cars, archived in QA-Board: whoever did it may have made another set to use.'])
      self.assertEqual(said({'sets': 'labels/cars@2027-09-01'}), [])
    # with dates, that are the server's to read
    self.assertEqual(said({'sets': ['labels/cars@2027-09-01', 'mine@2027-09-01T14:05Z']}), ['The batch "street" uses mine@2027-09-01T14:05Z: nothing there on its inputs.'])
    self.assertEqual(said({'sets': 'labels/old@2027-09-01'}), [])
    self.assertEqual(self.server.asked[-1]['sets'], ['labels/old@2027-09-01'])

  def test_a_date_is_part_of_the_question(self):
    run = self.given({'inputs': ['a.png'], 'annotations': {'sets': 'labels/cars@2027-09-01'}})[0]
    self.assertEqual(run.extra_parameters['input_annotations'], {'sets': ['labels/cars@2027-09-01']})
    # none at all: what there is
    with mock.patch('qaboard.ui.warning') as warning:
      self.given({'inputs': self.INPUTS, 'annotations': {'sets': 'labels/cars', 'labels': 'Car'}})
    self.assertEqual(warning.call_args.kwargs['hint'], 'There are: car, van.')

  def test_stops_on_annotations_it_cant_read(self):
    """Those of a newer server: a polygon isn't its box"""
    for region, kind in (({'type': 'polygon', 'points': [[0, 0], [5, 0], [5, 5]]}, 'of type polygon'), ({**BOX, 'type': 'rotated', 'angle': 30}, 'of type rotated'), (None, 'about the whole input')):
      self.server.annotations = [annotation(1, 'b.png', str(self.database)), {**annotation(2, 'a.png', str(self.database)), 'region': region}]
      with self.subTest(kind), self.assertRaisesRegex(BatchError, f"labels/cars, that has annotations this version of qa can't read on a.png .{kind}"):
        self.given({'inputs': self.INPUTS, 'annotations': {'sets': 'labels/cars'}})

  def test_when_the_server_lists_the_runs(self):
    # it doesn't need the annotations to know there is a run per input
    self.assertEqual([r.input for r in self.runs({'inputs': self.INPUTS, 'annotations': {'sets': 'labels/cars'}})], self.INPUTS)
    self.assertEqual(self.server.asked, [])
    self.assertEqual(len(self.runs({'inputs': self.INPUTS, 'annotations': {'sets': 'labels/cars'}, 'one_run_per': 'annotation'})), 3)
    # with the project's code, that can't ask: a run per input
    with mock.patch.dict(os.environ, {RESOLVED_COLLECTIONS_ENV: 'collections.json'}):
      self.assertEqual([r.input for r in self.runs({'inputs': self.INPUTS, 'annotations': {'sets': 'labels/cars'}, 'one_run_per': 'annotation'})], self.INPUTS)

  def test_redone_runs(self):
    """The annotations of now, but for the one the run is about: its region is the run's"""
    context = self.given({'inputs': ['a.png'], 'annotations': {'sets': 'labels/cars', 'labels': 'car'}, 'one_run_per': 'annotation'})[0]
    said = told(context.annotation, context.annotations)
    self.server.annotations[0] = annotation(1, 'a.png', str(self.database), x=2, version=2)
    spec = {'input_path': 'a.png', 'database': str(self.database), 'extra_parameters': context.extra_parameters, 'annotations': said['annotations']}
    with asking_annotations_with(self.server):
      redone, plain = of_redone(iter_runs([spec, {'input_path': 'b.png', 'database': str(self.database)}], 'default', 'linux', {'type': 'local'}), self.config)
    self.assertEqual((redone.annotation['version'], redone.annotation['region']['x']), (1, 1))
    self.assertEqual([(a['version'], a['region']['x']) for a in redone.annotations], [(2, 2)])
    self.assertEqual((plain.annotation, plain.annotations), (None, None))


class TestRuns(unittest.TestCase):
  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    self.tmp = Path(tmp.name)

  def context(self, annotations=None, annotation=None, **parameters):
    return RunContext(type='default', input_path=self.tmp / 'a.png', database=self.tmp, platform='linux', configurations=[], output_dir=self.tmp / 'run',
                      extra_parameters=parameters, annotation=annotation, annotations=annotations)

  def annotation(self, id='a', **more):
    return {'id': id, 'set': 'labels/cars', 'labels': ['car'], 'version': 1, 'region': BOX, **more}

  def test_a_region_that_a_script_made(self):
    self.assertEqual(self.context(input_region=BOX).annotation, {'labels': [], 'region': BOX})
    self.assertIsNone(self.context(input_region='left').annotation)
    self.assertIsNone(as_option(self.context(input_region=BOX), self.tmp))
    self.assertEqual(told(self.context(input_region=BOX).annotation, None), {'annotations': None, 'annotations_used': None})

  def test_the_option(self):
    short = self.context([self.annotation()], self.annotation())
    many = self.context([self.annotation(f'{i:016d}') for i in range(400)])
    for context, shares, looks in ((short, True, '{'), (many, True, str(self.tmp)), (many, False, 'gzip:'), (self.context([]), True, '{')):
      value = as_option(context, self.tmp, shares_folder=shares)
      self.assertTrue(value.startswith(looks), value[:50])
      self.assertLess(len(value), 20_000)
      self.assertEqual(from_option(value), (context.annotation, context.annotations, context.annotations_at))
    self.assertEqual(from_option('[{"region": {"x": 0, "y": 0, "w": 8, "h": 8}}]'), (None, [{'labels': [], 'region': {'x': 0, 'y': 0, 'w': 8, 'h': 8}}], None))
    self.assertEqual(from_option(as_option(replace(short, annotations_at=AT), self.tmp))[2], AT)
    for wrong in ('{', '3', '"a"', '{"annotations": [1]}', '[{"region": "left"}]', 'no/such/file.json', 'gzip:oops'):
      with self.subTest(wrong), self.assertRaises(ValueError):
        from_option(wrong)

  def test_done_again_when_they_changed(self):
    before = self.context([self.annotation(), self.annotation('b')])
    known = {'data': told(None, before.annotations)}
    same = lambda *annotations: same_as(self.context(list(annotations)), known)
    self.assertTrue(same(self.annotation('b'), self.annotation(version=4, color='#ff0000', set='labels/vehicles', description='seen')))
    # the same boxes, imported again in another set
    self.assertTrue(same(self.annotation('c'), self.annotation('d')))
    self.assertFalse(same(self.annotation()))
    self.assertFalse(same(self.annotation(labels=['van']), self.annotation('b')))
    # what scoring code may read
    self.assertFalse(same(self.annotation(attributes={'occluded': True}), self.annotation('b')))
    self.assertTrue(same(self.annotation(attributes={}), self.annotation('b')))
    self.assertFalse(same())
    # what the digest reads changed
    self.assertFalse(same_as(before, {'data': {'annotations_used': {**known['data']['annotations_used'], 'version': 0}}}))
    # it didn't use any, or a script made its region: nothing to compare
    self.assertTrue(same_as(self.context(), known))
    self.assertFalse(same_as(before, {'data': {}}))
    # in its folder
    self.assertFalse(same_as(before, None))
    (self.tmp / 'run').mkdir()
    (self.tmp / 'run' / 'run.json').write_text(json.dumps(known['data']))
    self.assertTrue(same_as(before, None))

  def test_what_the_server_is_told(self):
    about, other = self.annotation('b'), self.annotation('a')
    self.assertEqual([a['id'] for a in told(about, [other, about])['annotations']], ['b', 'a'])
    many = told(None, [self.annotation(str(i)) for i in range(150)])
    self.assertEqual((len(many['annotations']), many['annotations_used']['count']), (100, 150))
    # long attributes: their digest, that says whether they changed
    long, longer = self.annotation(attributes={'mask': 'x' * 5000}), self.annotation(attributes={'mask': 'y' * 5000})
    kept, changed = told(None, [long]), told(None, [longer])
    self.assertEqual(list(kept['annotations'][0]['attributes']), ['digest'])
    self.assertEqual(told(None, [self.annotation(attributes={'score': 0.5})])['annotations'][0]['attributes'], {'score': 0.5})
    self.assertEqual(annotations_change({'data': changed}, {'data': kept}), {'added': 0, 'removed': 0, 'changed': 1})
    self.assertEqual(long['attributes'], {'mask': 'x' * 5000})
    # none on this input isn't the same as none asked
    self.assertEqual(told(None, [])['annotations_used']['count'], 0)
    self.assertEqual({k: v for k, v in self.context([other]).obj.items() if k.startswith('annotation')}, told(None, [other]))

  def test_change(self):
    for case in json.loads((ROOT / 'tests' / 'fixtures' / 'annotations-change.json').read_text()):
      with self.subTest(case['name']):
        change = annotations_change(case['run'], case['reference'])
        self.assertEqual(change, case['change'])
        if change is not None:
          self.assertEqual(change_words(change), case['words'])

  def test_runs_about_annotations_that_are_gone(self):
    question = {'input_annotations': {'sets': ['labels/cars']}}
    about = lambda id, x=1: {**question, 'input_region': {**BOX, 'x': x, 'annotation': id}}
    known = [{'test_input_path': 'a.png', 'extra_parameters': parameters, 'data': {'batch': batch}} for batch, parameters in (
      ('all', about('1')), ('all', about('2')), ('all', about('3', 5)), ('other', about('4')), ('all', question), ('all', {**about('5'), 'input_annotations': {'sets': ['noise']}}))]
    now = [('all', 'a.png', about('1')), ('all', 'a.png', about('3', 6))]
    self.assertEqual(len(of_gone_annotations(now, known)), 2)
    self.assertEqual(of_gone_annotations([('all', 'a.png', question)], known), [])

  def test_runs_that_asked_for_others(self):
    asks = lambda *sets, **more: {'input_annotations': {'sets': list(sets)}, **more}
    known = [{'test_input_path': path, 'extra_parameters': parameters, 'data': {'batch': batch}} for batch, path, parameters in (
      ('all', 'a.png', asks('labels/cars')), ('all', 'a.png', asks('labels/v1')), ('all', 'a.png', {}), ('all', 'gone.png', asks('labels/v1')), ('other', 'a.png', asks('labels/v1')))]
    self.assertEqual(of_other_questions([('all', 'a.png', asks('labels/cars'))], known), 2)
    self.assertEqual(of_other_questions([('all', 'a.png', {})], known), 2)
    self.assertEqual(of_other_questions([], known), 0)


MAIN = """
def run(context):
  crop = context.annotation['region'] if context.annotation else None
  return {'n': len(context.annotations), 'x': crop['x'] if crop else -1}

def postprocess(metrics, context):
  return {**metrics, 'n': len(context.annotations), 'is_failed': False}
"""

class TestQaBatch(unittest.TestCase):
  """`qa batch`, that gives them to the `qa run` it starts"""
  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    self.project = Path(tmp.name).resolve()
    (self.project / 'qaboard.yaml').write_text('project: {name: group/cars, entrypoint: main.py}\ninputs: {database: {linux: ., windows: .}, batches: [batches.yaml]}\n')
    (self.project / 'main.py').write_text(MAIN)
    (self.project / 'batches.yaml').write_text('''
all: {inputs: [a.txt, b.txt], annotations: {sets: labels/cars}}
each: {inputs: [a.txt, b.txt], annotations: {sets: labels/cars}, one_run_per: annotation}
''')
    for name in 'ab':
      (self.project / f'{name}.txt').write_text(name)
    annotations = self.annotations = Annotations(*(annotation(i, 'a.txt', '.', x=i) for i in range(1, 4)))
    class Handler(BaseHTTPRequestHandler):
      def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        answer = json.dumps(annotations(body)).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(answer)))
        self.end_headers()
        self.wfile.write(answer)
      def log_message(self, *args):
        pass
    server = HTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    self.addCleanup(server.server_close)
    self.addCleanup(server.shutdown)
    self.url = f'http://127.0.0.1:{server.server_port}'

  def qa(self, *args):
    env = {**outside_ci(prefixes=('QA', 'CI')), 'PYTHONPATH': str(ROOT), 'QABOARD_URL': self.url, 'NO_PROXY': '*'}
    done = subprocess.run([sys.executable, '-m', 'qaboard', '--offline', *args], cwd=self.project, env=env, capture_output=True, text=True, timeout=120)
    self.assertEqual(done.returncode, 0, done.stderr)
    return done.stdout + done.stderr

  def results(self):
    found = [(json.loads((path.parent / 'run.json').read_text()), json.loads(path.read_text())) for path in self.project.glob('output/**/metrics.json')]
    return sorted((run['input_path'], metrics['n'], metrics['x'], run['annotations_used']['count']) for run, metrics in found)

  def test_all_of_them(self):
    self.qa('batch', 'all')
    self.assertEqual(self.results(), [('a.txt', 3, -1, 3), ('b.txt', 0, -1, 0)])
    # someone removes one: only its input runs again, in the same folder
    del self.annotations.annotations[0]
    said = self.qa('batch', '--action-on-existing', 'skip', 'all')
    self.assertIn('--input a.txt', said)
    self.assertNotIn('--input b.txt', said)
    self.assertEqual(self.results(), [('a.txt', 2, -1, 2), ('b.txt', 0, -1, 0)])
    self.assertNotIn('--input', self.qa('batch', '--action-on-existing', 'skip', 'all'))
    # a score computed again, against the annotations of now
    del self.annotations.annotations[0]
    self.qa('batch', '--action-on-existing', 'postprocess', 'all')
    self.assertEqual([(n, count) for _, n, _, count in self.results()], [(1, 1), (0, 0)])

  def fails(self, *args):
    env = {**outside_ci(prefixes=('QA', 'CI')), 'PYTHONPATH': str(ROOT), 'QABOARD_URL': self.url, 'NO_PROXY': '*'}
    done = subprocess.run([sys.executable, '-m', 'qaboard', '--offline', *args], cwd=self.project, env=env, capture_output=True, text=True, timeout=120)
    self.assertNotEqual(done.returncode, 0)
    return done.stderr

  def test_commands_people_copy(self):
    # it writes nothing, and the command it prints has the annotations
    said = self.qa('--dryrun', 'batch', 'all')
    self.assertIn('--annotations', said)
    self.assertEqual(list(self.project.glob('output/**/annotations')), [])
    # without them, it would replace the run that had some with one scored against nothing
    self.assertIn("doesn't have them", self.fails('--tuning', '{"input_annotations": {"sets": ["labels/cars"]}}', 'run', '--input', 'a.txt'))
    self.assertIn('is for `qa run`', self.fails('--annotations', '[]', 'batch', 'all'))

  def test_a_long_list(self):
    self.annotations.annotations = [annotation(i, 'a.txt', '.', x=i) for i in range(500)]
    said = self.qa('batch', 'all')
    self.assertRegex(said, r'--annotations \S+/annotations/[0-9a-f]{16}\.json')
    self.assertEqual(self.results()[0], ('a.txt', 500, -1, 500))

  def test_each(self):
    self.qa('batch', 'each')
    self.assertEqual(self.results(), [('a.txt', 3, x, 3) for x in (1, 2, 3)])
    listed = json.loads(self.qa('batch', 'each', '--list').split('\n]')[0] + '\n]')
    self.assertEqual([r['annotation']['region']['x'] for r in listed], [1, 2, 3])


if __name__ == '__main__':
  unittest.main()
