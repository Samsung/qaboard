"""
Tests for what scripts do with the project's data (docs/data-plan.md): qaboard.inputs.find(), and
qaboard.collections.create(), .save() and .list(), with the server faked: it answers like GET /api/v1/inputs,
POST /api/v1/collections, POST /api/v1/collections/<id>/versions and GET /api/v1/collections/resolve.
"""
import json
import json as json_module
import os
import tempfile
import unittest
from fnmatch import fnmatch
from pathlib import Path, PureWindowsPath
from unittest import mock

import requests

SERVER = 'http://qaboard.example.com'
PROJECT = 'group/repo'

INPUTS = [
  {"id": 1, "database": "/mnt/data", "path": "day/a.raw", "data": {"metadata": {"iso": 100, "sensor": "imx-a", "location": "outdoor"}}},
  {"id": 2, "database": "/mnt/data", "path": "night/b.raw", "data": {"metadata": {"iso": 800, "sensor": "imx-a", "location": "Indoor"}}},
  {"id": 3, "database": "/mnt/data", "path": "night/c.raw", "data": {"metadata": {"iso": 3200, "sensor": "imx-b", "location": "outdoor"}}},
  {"id": 4, "database": "/mnt/data", "path": "night/d.raw", "data": {}},
]


def response(status, body):
  r = requests.Response()
  r.status_code = status
  r._content = json.dumps(body).encode()
  r.headers['Content-Type'] = 'application/json'
  return r


class FakeServer:
  """The inputs of a project, and its collections: {name: [[ids of version 1], ...]}"""
  def __init__(self, inputs=INPUTS):
    self.inputs = list(inputs)
    self.collections = {}
    self.sets, self.annotations = [], []
    # {set: {input id: {id: annotation}}}
    self.imported = {}
    self.requests = []
    self.stale = False
    # a server from before only/exclude: it ignores them
    self.old = False
    # a server from before public ids (docs/design/public-ids.md): collections only have their integer id
    self.public_ids = True

  def described(self, name):
    index = list(self.collections).index(name)
    return {"id": 1 + index, **({"public_id": f"collectionpubid{'abcdefgh'[index]}"} if self.public_ids else {}), "project": PROJECT, "name": name, "ref": name, "latest_version": len(self.collections[name]),
            "size": len(self.collections[name][-1]), "description": "", "shared": False, "archived": False}

  def __call__(self, method, url, params=None, headers=None, json=None, **kwargs):
    params = dict(params or {})
    self.requests.append({"method": method, "url": url, "params": params, "json": json, "headers": dict(headers or {})})
    path = url.split('/api/v1/')[1]
    if (method, path) == ('GET', 'annotation-sets'):
      return response(200, {"sets": [s for s in self.sets if not s['archived'] or params.get('archived')]})
    if (method, path) == ('POST', 'annotations/import'):
      return self.import_annotations(json)
    if (method, path) == ('POST', 'inputs'):
      return self.add_inputs(json)
    if (method, path) == ('POST', 'annotations/find'):
      return self.find_annotations(**json)
    if (method, path) == ('GET', 'inputs'):
      offset, limit = int(params.get('offset', 0)), int(params['limit'])
      # like the server (backend/inputs/collections.py match_sql, checked against `match` on PostgreSQL)
      from qaboard.iterators import match
      only, exclude = (json_module.loads(params[k]) if params.get(k) else None for k in ('only', 'exclude'))
      searched = lambda i: {**(i['data'].get('metadata') or {}), "input_path": f"{i['database']}/{i['path']}", "rel_input_path": i['path']}
      matches = [i for i in self.inputs if (params.get('folder') or '') in f"{i['database']}/{i['path']}"
                 and (not only or match(searched(i), only)) and not (exclude and match(searched(i), exclude))]
      matched = [k for k in ('only', 'exclude') if params.get(k) and not self.old]
      return response(200, {"inputs": matches[offset:offset + limit], "total": len(matches), **({} if self.old else {"matched": matched})})
    if (method, path) == ('GET', 'collections'):
      return response(200, {"collections": [self.described(name) for name in self.collections]})
    if (method, path) == ('POST', 'collections'):
      if json['name'] in self.collections:
        return response(409, {"error": f"{PROJECT} already has a collection named {json['name']}.", "reason": "name_taken"})
      self.collections[json['name']] = [json['inputs']]
      return response(201, self.described(json['name']))
    if method == 'POST' and path.endswith('/versions'):
      ref = path.split('/')[1]
      if not self.public_ids and not ref.isdigit():
        return response(404, {"error": "not found"})
      name = list(self.collections)[int(ref) - 1 if ref.isdigit() else 'abcdefgh'.index(ref[-1])]
      if self.stale or json['base_version'] != len(self.collections[name]):
        return response(409, {"error": "Someone saved a version meanwhile", "reason": "stale_version", "latest_version": len(self.collections[name]) + self.stale})
      self.collections[name].append(json['inputs'])
      return response(201, {**self.described(name), "version": {"version": len(self.collections[name])}})
    if (method, path) == ('GET', 'collections/resolve'):
      ref = params['ref'].split(':')[-1]
      name, _, version = ref.partition('@')
      if name not in self.collections:
        return response(404, {"error": f"No collection named {name}"})
      number = int(version) if version else len(self.collections[name])
      by_id = {i['id']: i for i in self.inputs}
      return response(200, {"collection": self.described(name), "version": number, "project": PROJECT, "inputs": [
        {"id": id, "database": by_id[id]['database'], "path": by_id[id]['path'], **region, **({"metadata": by_id[id]['data'].get('metadata') or {}} if params.get('metadata') else {})}
        # a member is an input, or a region of it: {input, region}
        for id, region in ((m['input'], {"region": m['region']}) if isinstance(m, dict) else (m, {}) for m in self.collections[name][number - 1])]})
    return response(404, {"error": "not found"})

  def add_inputs(self, body):
    answer, added = [], 0
    for asked in body['inputs']:
      known = next((i for i in self.inputs if (i['database'], i['path']) == (asked['database'], asked['path'])), None)
      if known is None:
        known, added = {"id": 100 + len(self.inputs), "database": asked['database'], "path": asked['path'], "data": {}}, added + 1
        self.inputs.append(known)
      answer.append({k: known[k] for k in ('id', 'database', 'path')})
    return response(200, {"inputs": answer, "added": added, "known": len(answer) - added})

  def import_annotations(self, body):
    """Like the server (backend/api/input_annotations.py import_annotations): what each input has is replaced. Refuses those with a negative x"""
    done = dict.fromkeys(('added', 'updated', 'deleted', 'unchanged', 'kept'), 0)
    refused, created = [], body['set'] not in self.imported
    saved = self.imported.setdefault(body['set'], {})
    for of_input in body['inputs']:
      before, now = saved.get(of_input['input'], {}), {}
      for index, annotation in enumerate(of_input['annotations']):
        key = str(annotation.get('id') or f"auto:{index}")
        if (annotation['region'].get('x') or 0) < 0:
          refused.append({"input": of_input['input'], "id": annotation.get('id') and key, "index": index, "error": "`x` must be from 0"})
          continue
        now[key] = annotation
        done['added' if key not in before else 'unchanged' if before[key] == annotation else 'updated'] += 1
      done['deleted'] += len(set(before) - set(now))
      saved[of_input['input']] = now
    return response(200, {"set": {"id": 1, "name": body['set']}, "created": created, **done, "refused": refused})

  def find_annotations(self, project, sets=None, labels=None, inputs=None, after=None, limit=5000):
    """Like the server (backend/api/input_annotations.py find_annotations), but for archived sets, that only answer to their exact name"""
    current = [s for s in self.sets if not s['archived']]
    chosen = {s['id']: s for s in current if sets is None or any(fnmatch(s['name'], name) for name in sets)}
    path_of = {i['id']: f"{i['database']}/{i['path']}" for i in self.inputs}
    asked = None if inputs is None else {f"{i['database']}/{i['path']}".replace('//', '/') for i in inputs}
    found = sorted((f for f in self.annotations if f['set_id'] in chosen and (asked is None or path_of[f['input_id']] in asked)
                    and (labels is None or set(f['labels']) & set(labels))), key=lambda f: (path_of[f['input_id']], f['id']))
    start = 0 if after is None else [f['public_id'] for f in found].index(after) + 1
    page = found[start:start + limit]
    return response(200, {
      "annotations": page, "sets": [s for s in chosen.values() if s['id'] in {f['set_id'] for f in page}],
      "inputs": [{**{k: i[k] for k in ('id', 'database', 'path')}, "metadata": i['data'].get('metadata')} for i in self.inputs if i['id'] in {f['input_id'] for f in page}],
      "missing": [name for name in sets or [] if not any(fnmatch(s['name'], name) for s in current)],
      "next": page[-1]['public_id'] if len(found) > start + limit else None,
    })


class DataTestCase(unittest.TestCase):
  def setUp(self):
    self.server = FakeServer()
    environ = {k: v for k, v in os.environ.items() if not k.startswith(('QA_', 'QABOARD_'))}
    environ.update({'QABOARD_URL': SERVER, 'QABOARD_TOKEN': 'qab_secret'})
    for p in (mock.patch('requests.Session.request', side_effect=self.server), mock.patch.dict(os.environ, environ, clear=True)):
      p.start()
      self.addCleanup(p.stop)


COCO = {
  "images": [{"id": 1, "file_name": "a.png", "width": 100, "height": 50}, {"id": 2, "file_name": "night/b.png", "width": 100, "height": 50}],
  "categories": [{"id": 3, "name": "car"}, {"id": 4, "name": "bus"}],
  "annotations": [
    {"id": 10, "image_id": 1, "category_id": 3, "bbox": [1.5, 2, 30, 40], "iscrowd": 0},
    {"id": 11, "image_id": 1, "category_id": 4, "bbox": [70, -0.4, 30.3, 10], "iscrowd": 1, "attributes": {"occluded": True}, "score": 0.5},
  ],
}


class TestSaveAnnotations(DataTestCase):
  def save(self, annotations, name='labels/cars', **kwargs):
    import qaboard
    return qaboard.annotations.save(name, annotations, project=PROJECT, **kwargs)

  def sent(self):
    return [r['json'] for r in self.server.requests if r['url'].endswith('annotations/import')]

  def test_save_again_when_they_change(self):
    boxes = {"/mnt/data/night/b.raw": [{"id": 1, "x": 1, "y": 2, "w": 3, "h": 4, "label": "car"}, {"start": 1, "end": 2.5, "labels": ["horn", "loud"], "attributes": {"db": 80}}],
             ("/mnt/data", "new.raw"): []}
    saved = self.save(boxes, color='tomato', visibility='project')
    self.assertEqual((saved.created, saved.added, bool(saved)), (True, 2, True))
    self.assertEqual(str(saved), "labels/cars (new set): 2 added")
    request = self.sent()[0]
    self.assertEqual({k: request[k] for k in ('project', 'set', 'method', 'color', 'visibility')}, {'project': PROJECT, 'set': 'labels/cars', 'method': 'import', 'color': 'tomato', 'visibility': 'project'})
    # the file QA-Board didn't know was added
    new = self.server.inputs[-1]
    self.assertEqual((new['database'], new['path']), ('/mnt/data', 'new.raw'))
    self.assertIn({"input": new['id'], "annotations": []}, request['inputs'])
    self.assertIn([{"id": 1, "region": {"type": "bbox", "x": 1, "y": 2, "w": 3, "h": 4}, "labels": ["car"]},
                   {"region": {"type": "interval", "start": 1, "end": 2.5}, "labels": ["horn", "loud"], "attributes": {"db": 80}}], [i['annotations'] for i in request['inputs']])
    again = self.save(boxes)
    self.assertEqual((again.unchanged, bool(again)), (2, False))
    boxes["/mnt/data/night/b.raw"] = [{"id": 1, "x": 1, "y": 2, "w": 3, "h": 4, "label": "bus"}, {"id": 5, "x": -1, "y": 2, "w": 3, "h": 4}]
    changed = self.save(boxes)
    self.assertEqual((changed.updated, changed.deleted, len(changed.refused)), (1, 1, 1))
    self.assertEqual((changed.refused[0]['input'], changed.refused[0]['id']), ("/mnt/data/night/b.raw", '5'))
    self.assertEqual(str(changed), "labels/cars: 1 updated, 1 deleted, 1 refused")

  def test_what_find_gives_can_be_saved(self):
    import qaboard
    item = next(qaboard.inputs.find(project=PROJECT))
    self.save([(item, [{"region": {"type": "bbox", "x": 1, "y": 2, "w": 3, "h": 4, "annotation": {"id": "f"}}, "labels": "car"}])], method='model:x')
    self.assertEqual(self.sent()[0]['inputs'], [{"input": 1, "annotations": [{"region": {"type": "bbox", "x": 1, "y": 2, "w": 3, "h": 4}, "labels": ["car"]}]}])
    # its id is known: no need to add it
    self.assertFalse([r for r in self.server.requests if r['method'] == 'POST' and r['url'].endswith('/inputs')])

  def test_an_inputs_annotations_are_in_one_request(self):
    import qaboard.annotations
    box = lambda n: {"id": n, "x": n, "y": 0, "w": 1, "h": 1}
    with mock.patch.object(qaboard.annotations, 'SAVED_ANNOTATIONS', 3):
      saved = self.save((f"/mnt/data/{name}.raw", [box(n) for n in range(count)]) for name, count in (('a', 2), ('b', 2), ('c', 5), ('d', 1)))
    self.assertEqual([[len(i['annotations']) for i in request['inputs']] for request in self.sent()], [[2], [2], [5], [1]])
    self.assertEqual((saved.added, saved.created), (10, True))
    with mock.patch.object(qaboard.annotations, 'SAVED_INPUTS', 1), self.assertRaisesRegex(qaboard.annotations.CollectionError, "there twice"):
      self.save([("/mnt/data/a.raw", [box(1)]), ("/mnt/data/a.raw", [box(2)])])

  def test_mistakes(self):
    from qaboard.input_collections import CollectionError
    for wrong, why in (({"x": 1, "y": 2, "width": 3, "h": 4}, "unknown width"), ([1, 2, 3, 4], "can't be saved"), ({"label": "a", "labels": ["b"]}, "both")):
      with self.subTest(wrong=wrong), self.assertRaisesRegex(CollectionError, why):
        self.save({"/mnt/data/a.raw": [wrong]})
    self.assertEqual(self.sent(), [])

  def test_coco(self):
    from qaboard.annotations import from_coco
    from qaboard.input_collections import CollectionError
    first, second = from_coco(COCO, images="/mnt/images")
    self.assertEqual((first[0], second), ("/mnt/images/a.png", ("/mnt/images/night/b.png", [])))
    self.assertEqual(first[1][0], {"id": 10, "x": 1.5, "y": 2, "w": 30, "h": 40, "region": {"image_width": 100, "image_height": 50}, "label": "car"})
    # out of its image by a rounding: cut
    bus = first[1][1]
    self.assertEqual((bus['x'], bus['y'], bus['w'], round(bus['h'], 6)), (70, 0, 30, 9.6))
    self.assertEqual(bus['attributes'], {"occluded": True, "iscrowd": True, "score": 0.5})
    self.assertEqual([item for item, _ in from_coco(COCO, images=lambda image: ("s3://bucket", image['file_name']))], [("s3://bucket", "a.png"), ("s3://bucket", "night/b.png")])
    far = {**COCO, "annotations": [{**COCO['annotations'][0], "bbox": [90, 2, 30, 40]}]}
    self.assertEqual(next(from_coco(far, images=""))[1][0]['w'], 30)
    for wrong, why in (([], "file of results"), ({**COCO, "images": []}, "isn't in `images`"), ({**COCO, "categories": []}, "isn't in `categories`")):
      with self.subTest(why=why), self.assertRaisesRegex(CollectionError, why):
        list(from_coco(wrong))

  def test_coco_masks(self):
    from qaboard.annotations import from_coco
    annotation = COCO['annotations'][0]
    corners = [1.5, 2, 31.5, 2, 31.5, 42, 1.5, 42]
    said = lambda **more: next(from_coco({**COCO, "annotations": [{**annotation, **more}]}, images=""))[1][0].get('attributes')
    with mock.patch('click.secho') as echo:
      self.assertIsNone(said(area=1200, segmentation=[corners]))
      self.assertIsNone(said(area=1200, segmentation=[]))
      echo.assert_not_called()
      self.assertEqual(said(area=700, segmentation=[[*corners, 5, 5]]), {'area': 700})
      self.assertEqual(echo.call_args.args[0], "1 of the 1 annotations have a mask: only their boxes are kept.")

  def test_what_find_gives_again(self):
    """Its annotations, in another set or in the one they were imported in"""
    from qaboard.input_collections import CollectionError
    found = {"id": "uri77krxte74puod", "set": "labels/cars", "set_id": "abcdefghijklmnop", "version": 3, "labels": ["car"], "region": {"type": "bbox", "x": 1, "y": 2, "w": 3, "h": 4}}
    self.save({"/mnt/data/a.raw": [found]}, name='copy')
    self.save({"/mnt/data/a.raw": [{**found, "external_id": "17"}]})
    self.assertEqual([[a['id'] for i in request['inputs'] for a in i['annotations']] for request in self.sent()], [["uri77krxte74puod"], ["17"]])
    with self.assertRaisesRegex(CollectionError, "was drawn in labels/cars, not imported"):
      self.save({"/mnt/data/a.raw": [found]})

  def test_what_pandas_and_numpy_give(self):
    from qaboard.input_collections import CollectionError
    class Number:  # like numpy's
      def __init__(self, value): self.value = value
      def tolist(self): return self.value
    class Table:  # like a DataFrame
      columns = ['id', 'x']
      def to_dict(self, how): return [{"id": 3.0, "x": Number(10), "y": 20.0, "w": 5, "h": 5, "label": "car", "description": float('nan'), "attributes": {"score": Number(0.5), "from": float('nan')}}]
    self.save({"/mnt/data/a.raw": Table()})
    self.assertEqual(self.sent()[0]['inputs'][0]['annotations'], [{"id": 3, "region": {"type": "bbox", "x": 10, "y": 20.0, "w": 5, "h": 5}, "labels": ["car"], "attributes": {"score": 0.5, "from": None}}])
    box = {"x": 1, "y": 2, "w": 3, "h": 4}
    for wrong, why in (({"/mnt/data/a.raw": [{**box, "x": "1"}]}, "x is '1', not a number"), ({"/mnt/data/a.raw": [{**box, "x": float('inf')}]}, "not a number"),
                       ([box], "takes .input: its annotations"), ({"/mnt/data/a.raw": box}, "are a list"),
                       ({"/mnt/data/a.raw": [{"x": 0.1, "y": 0.2, "w": 0.3, "h": 0.4}, {"x": 0.5, "y": 0.5, "w": 0.5, "h": 0.5}]}, "fractions of the image"),
                       ({"/mnt/data/a.raw": [box], Path("/mnt/data/a.raw"): [box]}, "there twice")):
      with self.subTest(why), self.assertRaisesRegex(CollectionError, why):
        self.save(wrong)

  def test_command(self):
    from click.testing import CliRunner
    from qaboard.annotations import annotations
    with tempfile.TemporaryDirectory() as folder:
      file = Path(folder).resolve() / 'labels.json'
      file.write_text(json.dumps(COCO))
      more = []
      result = CliRunner().invoke(annotations, ['import', 'labels/cars', str(file), '--project', PROJECT, *more])
      # a wrong --images: the labels would go to files that don't exist
      self.assertIn("None of the 2 images are there", result.output)
      self.assertEqual((result.exit_code, self.sent()), (1, []))
      Path(folder, 'a.png').write_text('')
      result = CliRunner().invoke(annotations, ['import', 'labels/cars', str(file), '--project', PROJECT, *more])
      self.assertIn("1 of the 2 images aren't there", result.output)
      more = ['--allow-missing']
      self.assertEqual(result.exit_code, 0, result.output)
      self.assertTrue(result.output.endswith("labels/cars (new set): 2 added\n"), result.output)
      # next to the file by default
      self.assertEqual(f"{self.server.inputs[-2]['database']}/{self.server.inputs[-2]['path']}".replace('//', '/'), f"{file.parent.as_posix()}/a.png")
      file.write_text(json.dumps({**COCO, "annotations": [{**COCO['annotations'][0], "bbox": [-20, 2, 30, 40]}]}))
      result = CliRunner().invoke(annotations, ['import', 'labels/cars', str(file), '--project', PROJECT, *more])
      self.assertEqual(result.exit_code, 1)
      self.assertIn("a.png, annotation 10: `x` must be from 0", result.output)
      file.write_text('[')
      result = CliRunner().invoke(annotations, ['import', 'labels/cars', str(file), '--project', PROJECT, *more])
      self.assertIn("isn't a COCO file", result.output)


class TestFind(DataTestCase):
  def find(self, *args, **kwargs):
    from qaboard.inputs import find
    return [i.id for i in find(*args, project=PROJECT, **kwargs)]

  def test_inputs_with_their_metadata(self):
    from qaboard.inputs import find
    items = list(find(project=PROJECT))
    self.assertEqual([i.id for i in items], [1, 2, 3, 4])
    self.assertEqual((items[0].database, items[0].path, items[0].metadata), ('/mnt/data', 'day/a.raw', INPUTS[0]['data']['metadata']))
    self.assertEqual(items[3].metadata, {})
    request, = self.server.requests
    self.assertEqual(request['headers'].get('Authorization'), 'Bearer qab_secret')
    # only the inputs with runs that weren't deleted, no facets to count
    self.assertEqual({k: request['params'][k] for k in ('project', 'sort', 'facets', 'live', 'offset')},
                     {"project": PROJECT, "sort": "path", "facets": "0", "live": "1", "offset": 0})

  def test_only_and_exclude_are_the_servers(self):
    self.assertEqual(self.find(only={"iso": ">=800"}), [2, 3])
    # sent as they are: the server filters, nothing is matched here
    self.assertEqual(json.loads(self.server.requests[-1]['params']['only']), {"iso": ">=800"})
    self.assertNotIn('exclude', self.server.requests[-1]['params'])
    self.assertEqual(self.find(only={"iso": "<800"}), [1])
    self.assertEqual(self.find(only={"iso": ">=800", "sensor": ["imx-a", "imx-x"]}), [2])
    # wildcards, any case; the input's paths are there to filter on
    self.assertEqual(self.find(only={"location": "in*"}), [2])
    self.assertEqual(self.find(only={"rel_input_path": "night/*"}), [2, 3, 4])
    self.assertEqual(self.find(only={"rel_input_path": "night/*"}, exclude={"location": "outdoor"}), [2, 4])
    self.assertEqual(self.find(exclude={"sensor": "imx-a"}), [3, 4])
    self.assertEqual(json.loads(self.server.requests[-1]['params']['exclude']), {"sensor": "imx-a"})
    from qaboard.input_collections import CollectionError
    with self.assertRaises(CollectionError):
      self.find(only="iso>=800")

  def test_an_older_server_is_refused_rather_than_ignoring_the_filters(self):
    from qaboard.input_collections import CollectionError
    self.server.old = True
    with self.assertRaises(CollectionError) as e:
      self.find(only={"iso": ">=800"})
    self.assertIn('older than this qaboard', str(e.exception))
    # without filters, it works as before
    self.assertEqual(self.find(), [1, 2, 3, 4])

  def test_the_server_filters_paths(self):
    self.assertEqual(self.find(folder='/mnt/data/night', search='raw', database='/mnt/data', deleted_runs=True), [2, 3, 4])
    params = self.server.requests[-1]['params']
    self.assertEqual((params['folder'], params['q'], params['database'], params['live']), ('/mnt/data/night', 'raw', '/mnt/data', '0'))
    # inputs whose file the server found missing: left out, unless asked
    self.assertEqual(params['missing'], 'hide')
    self.find(missing_files=True)
    self.assertEqual(self.server.requests[-1]['params']['missing'], 'show')

  def test_pages_and_limit(self):
    with mock.patch('qaboard.inputs.PAGE', 3):
      self.assertEqual(self.find(), [1, 2, 3, 4])
      self.assertEqual([r['params']['offset'] for r in self.server.requests], [0, 3])
      self.server.requests.clear()
      # a generator: no more pages than needed
      self.assertEqual(self.find(limit=2), [1, 2])
      self.assertEqual(len(self.server.requests), 1)


class TestCollections(DataTestCase):
  def test_create_save_list(self):
    from qaboard import inputs
    from qaboard.input_collections import create, get, list_collections, CollectionError
    import qaboard
    night = inputs.find(only={"rel_input_path": "night/*"}, project=PROJECT)
    collection = create("night/all", night, notes="From a script", project=PROJECT)
    self.assertEqual((collection.name, collection.version, [i.id for i in collection]), ('night/all', 1, [2, 3, 4]))
    posted = next(r for r in self.server.requests if r['method'] == 'POST')['json']
    # personal by default, like the web app's
    self.assertEqual(posted, {"project": PROJECT, "name": "night/all", "inputs": [2, 3, 4], "shared": False, "notes": "From a script"})
    # what was created comes back with the inputs' metadata
    self.assertEqual(collection.inputs[0].metadata['iso'], 800)

    second = collection.save([i for i in collection if i.metadata.get('iso')], notes="Only those with an ISO")
    self.assertEqual((second.version, [i.id for i in second], second.pinned_ref), (2, [2, 3], 'night/all@2'))
    # URLs name collections by their public id (docs/design/public-ids.md)
    self.assertEqual(collection.public_id, 'collectionpubida')
    self.assertIn('/api/v1/collections/collectionpubida/versions', [r['url'].split(SERVER)[-1] for r in self.server.requests if r['method'] == 'POST'])
    self.assertEqual([i.id for i in get('night/all@1', project=PROJECT)], [2, 3, 4])

    # from a version that isn't the latest anymore: nobody's changes are lost
    with self.assertRaises(CollectionError) as stale:
      collection.save([1])
    self.assertEqual(stale.exception.status, 409)
    self.assertIn('get the collection again', str(stale.exception))
    # by name: the latest version, whatever it is; ids and {"id": ...} work
    third = qaboard.collections.save("night/all", [1, {"id": 2}], project=PROJECT)
    self.assertEqual((third.version, [i.id for i in third]), (3, [1, 2]))

    with self.assertRaises(CollectionError) as taken:
      create("night/all", [1], project=PROJECT)
    self.assertEqual(taken.exception.status, 409)

    listed = qaboard.collections.list(project=PROJECT)
    self.assertEqual(listed, list_collections(project=PROJECT))
    self.assertEqual([(c.ref, c.latest_version, c.size, c.shared) for c in listed], [('night/all', 3, 2, False)])
    self.assertEqual([c.public_id for c in listed], ['collectionpubida'])
    # the module still has Python's list
    self.assertEqual(qaboard.collections.sidecar_rules()['*'], ['{stem}.metadata.yaml', '{stem}.yaml'])

  def test_crops_saved_again_keep_their_region(self):
    """Bug: collection.save([*collection, ...]) sent only the inputs' ids, and their crops became whole inputs"""
    from qaboard.input_collections import create, get
    region = {"type": "bbox", "x": 1, "y": 2, "w": 3, "h": 4, "annotation": {"id": "abcdefghijklmnop", "labels": ["sky"], "version": 2}}
    other = {"type": "bbox", "x": 5, "y": 5, "w": 5, "h": 5}
    self.server.collections['crops'] = [[{"input": 2, "region": region}, {"input": 2, "region": other}, 3]]
    collection = get('crops', project=PROJECT)
    second = collection.save([*collection, 4], notes="One more")
    self.assertEqual(self.server.collections['crops'][1], [{"input": 2, "region": region}, {"input": 2, "region": other}, 3, 4])
    self.assertEqual([(i.id, i.region, (i.annotation or {}).get('labels')) for i in second],
                     [(2, {k: v for k, v in region.items() if k != 'annotation'}, ['sky']), (2, other, None), (3, None, None), (4, None, None)])
    # in another collection too, and as mappings
    create('sky', [collection.inputs[0], {"id": 2, "region": other}], project=PROJECT)
    self.assertEqual(self.server.collections['sky'], [[{"input": 2, "region": region}, {"input": 2, "region": other}]])

  def test_servers_from_before_public_ids(self):
    from qaboard.input_collections import create
    self.server.public_ids = False
    collection = create("night/all", [2, 3], project=PROJECT)
    self.assertEqual((collection.id, collection.public_id), (1, None))
    second = collection.save([2])
    self.assertEqual(second.version, 2)
    self.assertIn('/api/v1/collections/1/versions', [r['url'].split(SERVER)[-1] for r in self.server.requests if r['method'] == 'POST'])

  def test_inputs_need_ids(self):
    from qaboard.input_collections import create, CollectionError
    with self.assertRaises(CollectionError) as e:
      create("night/all", ["night/b.raw"], project=PROJECT)
    self.assertIn('qaboard.inputs.add', str(e.exception))
    self.assertEqual(self.server.requests, [])


class TestAnnotations(DataTestCase):
  def setUp(self):
    super().setUp()
    annotation = lambda id, input_id, labels, set_id=1, **said: {"id": id, "public_id": f"annotation{id}", "input_id": input_id, "set_id": set_id, "labels": labels, **said,
                                                                 "region": {"type": "bbox", "x": id, "y": 0, "w": 5, "h": 5}, "version": 1}
    self.server.sets = [{"id": 1, "public_id": "missed", "name": "dana/missed", "color": "red", "archived": False}, {"id": 2, "public_id": "old", "name": "dana/missed", "archived": True},
                        {"id": 3, "public_id": "truth", "name": "dana/truth", "archived": False}]
    self.server.annotations = [annotation(1, 2, ["car", "dark"], description="In the shadow", color="#fff", attributes={"score": 0.5}), annotation(2, 2, ["person"]), annotation(3, 3, []), annotation(4, 3, ["car"], set_id=3),
                         annotation(5, 1, ["car"], set_id=2)]

  def test_the_regions_of_a_set(self):
    import qaboard
    with mock.patch('qaboard.annotations.PAGE', 1):
      found = list(qaboard.annotations.find("dana/missed", project=PROJECT))
    self.assertEqual([(i.id, i.path, i.region['x'], i.annotation['id']) for i in found], [(2, 'night/b.raw', 1, 'annotation1'), (2, 'night/b.raw', 2, 'annotation2'), (3, 'night/c.raw', 3, 'annotation3')])
    self.assertEqual([{k: v for k, v in i.annotation.items() if k != 'region'} for i in found], [
      {"id": "annotation1", "set": "dana/missed", "set_id": "missed", "labels": ["car", "dark"], "description": "In the shadow", "color": "#fff", "attributes": {"score": 0.5}, "version": 1},
      {"id": "annotation2", "set": "dana/missed", "set_id": "missed", "labels": ["person"], "color": "red", "version": 1}, {"id": "annotation3", "set": "dana/missed", "set_id": "missed", "labels": [], "color": "red", "version": 1}])
    # where it is, in both
    self.assertEqual(found[0].annotation['region'], found[0].region)
    self.assertNotIn('annotation', found[0].region)
    self.assertEqual(found[0].metadata['iso'], 800)

  def test_two_regions_of_an_input_are_two_items(self):
    import qaboard
    first, second, third = qaboard.annotations.find("dana/missed", project=PROJECT)
    again = next(qaboard.annotations.find("dana/missed", project=PROJECT))
    self.assertNotEqual(first, second)
    self.assertEqual((first, hash(first), len({first, second, third, again})), (again, hash(again), 3))
    self.assertNotIn(second, [first, third])

  def test_saved_as_a_collection(self):
    import qaboard
    qaboard.collections.create("missed/dark", qaboard.annotations.find("dana/missed", labels="dark", project=PROJECT), project=PROJECT)
    member, = self.server.collections["missed/dark"][0]
    self.assertEqual((member['input'], member['region']['annotation']['id']), (2, 'annotation1'))

  def test_several_sets_labels_and_files(self):
    import qaboard
    found = lambda *args, **kwargs: [i.annotation['id'] for i in qaboard.annotations.find(*args, project=PROJECT, **kwargs)]
    # every set, but the archived
    self.assertEqual(found(), ['annotation1', 'annotation2', 'annotation3', 'annotation4'])
    self.assertEqual([r['url'].split('/api/v1/')[1] for r in self.server.requests], ['annotations/find'])
    self.assertEqual(found("dana/*", labels="car"), ['annotation1', 'annotation4'])
    self.assertEqual(found(["dana/truth", "dana/missed"], labels=["person", "car"]), ['annotation1', 'annotation2', 'annotation4'])
    # files: items, pairs, paths, in several requests
    item = next(iter(qaboard.inputs.find(project=PROJECT, search="b.raw", folder="b.raw")))
    c = f"{INPUTS[2]['database']}/{INPUTS[2]['path']}"
    self.server.requests.clear()
    with mock.patch('qaboard.annotations.CHUNK', 1):
      self.assertEqual(found(inputs=[item, c, (INPUTS[2]['database'], INPUTS[2]['path'])]), ['annotation1', 'annotation2', 'annotation3', 'annotation4'])
    self.assertEqual(len(self.server.requests), 3)
    self.assertEqual(found(inputs=[INPUTS[2]['path']], database=INPUTS[2]['database'], labels="car"), ['annotation4'])
    self.server.requests.clear()
    self.assertEqual((found(inputs=[]), self.server.requests), ([], []))

  def test_files_of_a_relative_database(self):
    """`database: data` in qaboard.yaml: runs name their inputs in it, and context.input_path is absolute"""
    import qaboard
    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp).resolve()
      with mock.patch('qaboard.annotations.current_project', return_value=PROJECT), mock.patch('qaboard.config.root_qatools', root), \
           mock.patch('qaboard.inputs._databases_of', return_value=[('data', root / 'data'), ('/mnt/data', Path('/mnt/data'))]):
        list(qaboard.annotations.find(inputs=[root / 'data/street/1.png', '/mnt/data/2.png'], project=PROJECT))
      self.assertEqual(self.server.requests[-1]['json']['inputs'], [
        {'database': '/', 'path': (root / 'data/street/1.png').relative_to('/').as_posix()}, {'database': '/', 'path': 'mnt/data/2.png'},
        {'database': 'data', 'path': 'street/1.png'},
      ])

  def test_no_such_set(self):
    import qaboard
    with self.assertRaises(qaboard.collections.CollectionNotFound) as e:
      list(qaboard.annotations.find("dana/mised", project=PROJECT))
    self.assertIn("There are: dana/missed, dana/truth.", str(e.exception))


class TestPlatformPath(unittest.TestCase):
  def test_windows_paths_go_through_the_sites_mappings(self):
    from qaboard import compat
    from qaboard.input_collections import platform_path, CollectionInput
    item = CollectionInput(id=1, database='/mnt/data', path='night/b.raw')
    if os.name != 'nt':
      self.assertEqual(item.absolute_path.as_posix(), '/mnt/data/night/b.raw')
    with mock.patch.object(compat, 'mappings', (('\\\\server\\share', '/mnt/data'),)), mock.patch.object(compat, 'rewrites', ()):
      self.assertEqual(platform_path('/mnt/data', 'night/b.raw', windows=True), PureWindowsPath('//server/share/night/b.raw'))
      # the identity doesn't change
      self.assertEqual((item.database, item.path), ('/mnt/data', 'night/b.raw'))
      # relative databases (inputs inside the project) stay relative
      self.assertEqual(platform_path('inputs', 'a.png', windows=True).as_posix(), 'inputs/a.png')
