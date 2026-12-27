"""
Smart search of inputs (backend/embeddings.py): the service's answers, the vectors in memory and their ranking, and
the job that makes them (jobs/index_inputs.py). The job against a database and the API: integration_tests/test_smart_search.py.
"""
import datetime
import importlib.util
import sys
from pathlib import Path

import numpy as np
import pytest

from backend import embeddings


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
  # texts' vectors are also cached in Redis, which parallel tests share
  from backend import hybrid_cache
  monkeypatch.setattr(hybrid_cache, 'redis_available', lambda: False)
  monkeypatch.setattr(embeddings, '_info', {"at": 0.0, "value": None, "error": None})
  hybrid_cache.thread_local.caches = {}
  embeddings._indexes.clear()


def at(minutes: int) -> datetime.datetime:
  return datetime.datetime(2026, 12, 1) + datetime.timedelta(minutes=minutes)


def row(input_id, vector, minutes=0):
  vector = np.asarray(vector, dtype=np.float32)
  return (input_id, embeddings.to_bytes(vector / np.linalg.norm(vector)), at(minutes))


def test_off_without_a_service(monkeypatch):
  monkeypatch.delenv('QABOARD_EMBEDDINGS_URL', raising=False)
  assert not embeddings.configured()
  assert embeddings.status() == {"configured": False, "available": False, "model": None, "error": None}
  monkeypatch.setenv('QABOARD_EMBEDDINGS_URL', ' http://embeddings:8000/ ')
  assert embeddings.url() == 'http://embeddings:8000'


def test_info_is_checked_and_believed_a_while(monkeypatch):
  monkeypatch.setenv('QABOARD_EMBEDDINGS_URL', 'http://embeddings:8000')
  answers = []
  monkeypatch.setattr(embeddings, '_call', lambda method, path, payload=None: answers.append(path) or {"model": "clip", "dim": 3})
  assert embeddings.info() == {"model": "clip", "dim": 3}
  assert embeddings.info() == {"model": "clip", "dim": 3}
  assert answers == ['/info']
  assert embeddings.status() == {"configured": True, "available": True, "model": "clip", "error": None}


@pytest.mark.parametrize('answer', [{"model": "", "dim": 3}, {"model": "clip", "dim": 0}, {"model": "clip", "dim": "512"}, {}])
def test_invalid_info_is_refused_and_remembered(monkeypatch, answer):
  monkeypatch.setenv('QABOARD_EMBEDDINGS_URL', 'http://embeddings:8000')
  calls = []
  monkeypatch.setattr(embeddings, '_call', lambda method, path, payload=None: calls.append(path) or answer)
  with pytest.raises(embeddings.Unavailable):
    embeddings.info()
  # asked again after FAILED_TTL_S only: a search doesn't wait on a broken service each time
  with pytest.raises(embeddings.Unavailable):
    embeddings.info()
  assert len(calls) == 1


def test_vectors_are_normalized_and_checked():
  vectors = embeddings.normalized([[3, 4], [0, 0]], 2)
  assert np.allclose(vectors, [[0.6, 0.8], [0, 0]])
  for bad in ([[1, 2, 3]], [[1, float('nan')]], [1, 2], "no", [[1, "x"]]):
    with pytest.raises(embeddings.Unavailable):
      embeddings.normalized(bad, 2)


def test_texts_and_images_are_embedded_by_the_service(monkeypatch):
  monkeypatch.setenv('QABOARD_EMBEDDINGS_URL', 'http://embeddings:8000')
  sent = []

  def call(method, path, payload=None):
    sent.append((path, payload))
    if path == '/info':
      return {"model": "clip", "dim": 2}
    key = 'texts' if path == '/embed/texts' else 'images'
    return {"embeddings": [[1, 1] for _ in payload[key]]}
  monkeypatch.setattr(embeddings, '_call', call)
  model, vector = embeddings.embed_text('  a cyclist  ')
  # its caption minus 0.8 of its projection on a blank image's (here the same vector)
  assert model == 'clip' and np.allclose(vector, [0.2 * 2 ** -0.5] * 2)
  assert [payload for path, payload in sent if path == '/embed/texts'] == [{"texts": ["a photo of a cyclist."]}, {"texts": ["a blank, empty image."]}]
  # a search typed again isn't sent again, nor the blank image's caption
  embeddings.embed_text('a cyclist')
  embeddings.embed_text('lens flare')
  assert [payload for path, payload in sent if path == '/embed/texts'][2:] == [{"texts": ["a photo of lens flare."]}]
  model, vectors = embeddings.embed_images([b'\xff\xd8a', b'\xff\xd8b'])
  assert vectors.shape == (2, 2)
  assert sent[-1][1] == {"images": ['/9hh', '/9hi']}

  # a service that answers fewer vectors than images
  monkeypatch.setattr(embeddings, '_call', lambda method, path, payload=None: {"model": "clip", "dim": 2} if path == '/info' else {"embeddings": [[1, 0]]})
  with pytest.raises(embeddings.Unavailable):
    embeddings.embed_images([b'a', b'b'])


def test_the_index_ranks_the_candidates_it_has():
  index = embeddings.Index('clip')
  index.add([row(1, [1, 0, 0]), row(2, [0, 1, 0]), row(3, [1, 1, 0], minutes=1)])
  ids, scores = index.rank([3, 2, 1, 99], np.array([1, 0, 0], dtype=np.float32))
  # 99 has no embedding: not ranked
  assert ids.tolist() == [1, 3, 2]
  assert scores[0] == pytest.approx(1, abs=1e-3) and scores[1] == pytest.approx(2 ** -0.5, abs=1e-3)
  # only the candidates: the filters decide which inputs
  assert index.rank([2], np.array([1, 0, 0], dtype=np.float32))[0].tolist() == [2]
  assert index.rank([], np.array([1, 0, 0], dtype=np.float32))[0].tolist() == []
  # ties keep the candidates' order (the filters' order: the latest run first)
  index.add([row(4, [0, 1, 0], minutes=2)])
  assert index.rank([4, 2], np.array([1, 0, 0], dtype=np.float32))[0].tolist() == [4, 2]
  assert index.rank([2, 4], np.array([1, 0, 0], dtype=np.float32))[0].tolist() == [2, 4]
  # a query of another size (the model changed under the same name): nothing ranked rather than an error
  assert index.rank([1], np.array([1, 0], dtype=np.float32))[0].tolist() == []


def test_the_index_reads_what_changed_since_it_last_read(monkeypatch):
  index = embeddings.Index('clip')
  reads = []
  stored = [[row(1, [1, 0]), row(2, [0, 1], minutes=1)], [row(2, [1, 0], minutes=1), row(3, [1, 1], minutes=5)], []]
  monkeypatch.setattr(index, 'read_since', lambda since: reads.append(since) or stored[len(reads) - 1])
  index.refresh(force=True)
  assert len(index) == 2 and reads == [None]
  # within REFRESH_EVERY_S: no query
  index.refresh()
  assert len(reads) == 1
  index.refresh(force=True)
  # from the last row's time, included: rows of that instant may have been committed after the read
  assert reads[1] == at(1)
  assert len(index) == 3
  # input 2 was embedded again: replaced, not appended
  assert np.allclose(index.vector(2), [1, 0], atol=1e-3)
  index.refresh(force=True)
  assert reads[2] == at(5) and len(index) == 3
  assert index.vector(42) is None


def test_rows_of_another_size_start_the_index_again():
  index = embeddings.Index('clip')
  index.add([row(1, [1, 0])])
  index.add([row(2, [1, 0, 0], minutes=1)])
  assert len(index) == 1 and index.vector(1) is None and index.vector(2) is not None


def test_one_model_in_memory_at_a_time(monkeypatch):
  monkeypatch.setattr(embeddings.Index, 'refresh', lambda self, force=False: None)
  first = embeddings.index_of('a')
  assert embeddings.index_of('a') is first
  embeddings.index_of('b')
  assert list(embeddings._indexes) == ['b']


def test_small_projects_never_load_every_input_s_vectors(monkeypatch):
  """Loading the server's vectors made each process's first search wait for seconds, for a project of 1,000 inputs"""
  from backend import background
  submitted, reads = [], []
  stored = {i: row(i, [1, i]) for i in range(1, 11)}

  def read_index(model, ids):
    reads.append(len(ids))
    index = embeddings.Index(model)
    index.add([stored[i] for i in ids if i in stored])
    return index
  monkeypatch.setattr(embeddings, 'read_index', read_index)
  monkeypatch.setattr(embeddings, 'project_patterns', lambda: ((), ()))
  monkeypatch.setattr(embeddings.Index, 'read_since', lambda self, since: list(stored.values()) if since is None else [])
  monkeypatch.setattr(background, 'submit', lambda key, work, lane='main': submitted.append(work))
  monkeypatch.setattr(embeddings, 'DIRECT_MAX', 3)
  monkeypatch.setattr(embeddings, 'DIRECT_MAX_WITHOUT_INDEX', 5)
  query = np.array([1, 0], dtype=np.float32)

  ids, scores, where = embeddings.rank('clip', [3, 1, 99], query)
  assert ids.tolist() == [1, 3] and where == 'database' and submitted == [] and not embeddings._indexes
  # more: still at once, and the index loads in the background, for the next ones
  ids, few, where = embeddings.rank('clip', [4, 3, 2, 1], query)
  assert ids.tolist() == [1, 2, 3, 4] and where == 'database, loading the index' and reads == [3, 4]
  submitted.pop()()
  ids, same, where = embeddings.rank('clip', [4, 3, 2, 1], query)
  assert where == 'memory' and reads == [3, 4]
  # the same scores, wherever they come from: the pages of a search may be served by different processes
  assert same.tolist() == few.tolist()
  # too many to read each time: the search waits for the index
  embeddings._indexes.clear()
  assert embeddings.rank('clip', list(range(1, 11)), query)[2] == 'loaded the index'


@pytest.fixture
def job(monkeypatch):
  """jobs/index_inputs.py with a fake database: its queries are replaced in each test"""
  import types
  from unittest.mock import MagicMock
  before = set(sys.modules)
  database = types.ModuleType('backend.database')
  database.db_session = MagicMock(name='db_session')
  database.engine = MagicMock(name='engine')
  database.rows_changed = lambda result: result.rowcount
  monkeypatch.setitem(sys.modules, 'backend.database', database)
  spec = importlib.util.spec_from_file_location('backend.jobs._index_inputs_under_test', Path(embeddings.__file__).parent / 'jobs' / 'index_inputs.py')
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  yield module
  for name in sorted(set(sys.modules) - before, reverse=True):
    if name.startswith('backend.'):
      imported = sys.modules.pop(name)
      parent, _, child = name.rpartition('.')
      if getattr(sys.modules.get(parent), child, None) is imported:
        delattr(sys.modules[parent], child)


def test_the_jobs_parameters(job):
  from backend.jobs.params import ParamsError
  assert job.validate({}) == {"minutes": 10, "per_minute": 120, "batch": 16, "retry_after_days": 7}
  assert job.validate({"per_minute": 600, "minutes": 60})['per_minute'] == 600
  for bad in ({"per_minute": 0}, {"minutes": True}, {"batch": 1000}, {"what": 1}, {"minutes": "5"}):
    with pytest.raises(ParamsError):
      job.validate(bad)
  assert job.describe(job.validate({})) == "Index inputs for smart search, 120 a minute for 10 minutes"
  # the worker's schedule is a valid one
  assert job.SCHEDULE['kind'] == 'index_inputs' and job.validate(job.SCHEDULE['params'])


class Report:
  def __init__(self):
    self.counters, self.values, self.logs, self.errors = {}, {}, [], []

  def add(self, **counters):
    for key, value in counters.items():
      self.counters[key] = self.counters.get(key, 0) + value

  def set(self, **values):
    self.values.update(values)

  def log(self, message, level='info'):
    self.logs.append(message)

  def error_message(self, message, **context):
    self.errors.append(message)

  def should_stop(self):
    return False


def fake_catalog(job, monkeypatch, inputs, model='clip'):
  """inputs: {id: (jpeg, source, mtime, error)}: what image_of answers. Returns the rows saved."""
  monkeypatch.setenv('QABOARD_EMBEDDINGS_URL', 'http://embeddings:8000')
  saved = {}
  monkeypatch.setattr(job, 'to_do', lambda model, retry_before, limit: [{"id": i, "database": "/d", "path": f"{i}.jpg"} for i in sorted(inputs, reverse=True) if i not in saved][:limit])
  monkeypatch.setattr(job, 'save', lambda model, rows: saved.update({r['test_input_id']: r for r in rows}))
  monkeypatch.setattr(job, 'left', lambda model, retry_before: len(set(inputs) - set(saved)))
  monkeypatch.setattr(job, 'counts', lambda model, retry_before: {
    "indexed": sum(1 for r in saved.values() if r['embedding'] is not None),
    "skipped": sum(1 for r in saved.values() if r['embedding'] is None),
    "new": len(set(inputs) - set(saved)), "retry": 0})
  monkeypatch.setattr(job, 'image_of', lambda row: inputs[row['id']])
  monkeypatch.setattr(job.time, 'sleep', lambda s: None)
  monkeypatch.setattr(embeddings, 'info', lambda: {"model": model, "dim": 2})
  monkeypatch.setattr(embeddings, 'embed_images', lambda jpegs: (model, embeddings.normalized([[1, len(j)] for j in jpegs], 2)))
  return saved


def test_the_job_embeds_what_has_an_image_and_says_why_the_others_dont(job, monkeypatch):
  saved = fake_catalog(job, monkeypatch, {1: (b'a', 'file', at(3), None), 2: (None, None, None, 'not_on_server'), 3: (b'bbb', 'preview', None, None)})
  report = Report()
  job.run(job.validate({"batch": 2}), report)
  assert report.counters == {"inputs_indexed": 2, "inputs_without_image": 1, "indexed_from_files": 1, "indexed_from_previews": 1,
                             "skipped_not_on_server": 1}
  assert report.values == {"model": "clip", "inputs_left": 0, "inputs_indexed_total": 2, "inputs_skipped_total": 1}
  # what it did, in words, at the start and the end
  assert report.logs[0] == "3 inputs to index with clip: 3 new, 0 to try again (0 indexed so far)."
  assert report.logs[-1] == ("Indexed 2 inputs (1 from their files, 1 from previews runs sent), 1 input without an image (1 not on the server)."
                             " 0 inputs left: every input was tried; 2 indexed with clip in all, 1 without an image.")
  assert saved[2] == {"test_input_id": 2, "embedding": None, "source": None, "file_mtime": None, "error": 'not_on_server'}
  assert saved[3]['source'] == 'preview' and saved[3]['error'] is None and saved[3]['file_mtime'] is None
  assert saved[1]['file_mtime'] == at(3)
  assert np.allclose(embeddings.from_bytes(saved[1]['embedding']), np.array([1, 1]) / 2 ** 0.5, atol=1e-3)


def test_the_job_says_why_inputs_have_no_image(job, monkeypatch):
  fake_catalog(job, monkeypatch, {1: (None, None, None, 'no_thumbnail'), 2: (None, None, None, 'folder'),
                                  3: (None, None, None, 'thumbnail_failed: pillow: OSError: truncated'), 4: (None, None, None, 'no_thumbnail')})
  report = Report()
  job.run(job.validate({}), report)
  assert report.counters == {"inputs_indexed": 0, "inputs_without_image": 4, "indexed_from_files": 0, "indexed_from_previews": 0,
                             "skipped_no_thumbnail": 2, "skipped_folder": 1, "skipped_thumbnail_failed": 1}
  assert report.logs[-1].startswith("Indexed 0 inputs, 4 inputs without an image (2 not an image, 1 a folder without images, 1 unreadable).")
  assert [job.reason_of(e) for e in ('no_thumbnail', 'thumbnail_failed: av: x', 'missing_file', None, 'what')] == ['no_thumbnail', 'thumbnail_failed', 'missing_file', 'other', 'other']
  # files that aren't images aren't tried again by the job, those it couldn't reach are
  assert set(job.FINAL) == {'no_thumbnail', 'folder', 'thumbnail_failed'}


def test_the_job_says_when_there_is_nothing_to_do(job, monkeypatch):
  fake_catalog(job, monkeypatch, {})
  monkeypatch.setattr(job, 'counts', lambda model, retry_before: {"indexed": 1200, "skipped": 30, "new": 0, "retry": 0})
  report = Report()
  job.run(job.validate({}), report)
  assert report.logs == ["Nothing to do: 1,200 inputs indexed with clip, 30 inputs without an image."]
  assert report.values == {"model": "clip", "inputs_left": 0, "inputs_indexed_total": 1200, "inputs_skipped_total": 30}


def test_the_job_says_it_stopped_after_its_minutes(job, monkeypatch):
  fake_catalog(job, monkeypatch, {i: (b"a", "file", at(0), None) for i in range(1, 200)})
  clock = iter(range(0, 100_000, 7))
  monkeypatch.setattr(job.time, 'monotonic', lambda: next(clock))
  report = Report()
  job.run(job.validate({"minutes": 3, "batch": 2}), report)
  assert 0 < report.counters["inputs_indexed"] < 199
  assert any(line.startswith("Stopped after 3 minutes") for line in report.logs)
  assert any(line.startswith("So far: Indexed") for line in report.logs)
  assert report.values['inputs_left'] == 199 - report.counters['inputs_indexed']


def test_the_job_stops_when_the_service_fails_or_changes_model(job, monkeypatch):
  saved = fake_catalog(job, monkeypatch, {1: (b'a', 'file', at(0), None)})
  def fail(jpegs):
    raise embeddings.Unavailable("The embeddings service didn't answer")
  monkeypatch.setattr(embeddings, 'embed_images', fail)
  report = Report()
  job.run(job.validate({}), report)
  assert report.errors == ["The embeddings service didn't answer"] and saved == {}

  monkeypatch.setattr(embeddings, 'embed_images', lambda jpegs: ('siglip', embeddings.normalized([[1, 0]], 2)))
  report = Report()
  job.run(job.validate({}), report)
  # not saved under the old model's name
  assert saved == {} and 'siglip' in report.logs[-2]


def test_the_job_waits_for_people_s_thumbnails_then_gives_up(job, monkeypatch):
  from backend.thumbnails import Busy
  saved = fake_catalog(job, monkeypatch, {1: (b'a', 'file', at(0), None)})
  def busy(row):
    raise Busy()
  monkeypatch.setattr(job, 'image_of', busy)
  clock = iter(range(0, 10_000, 5))
  monkeypatch.setattr(job.time, 'monotonic', lambda: next(clock))
  report = Report()
  job.run(job.validate({}), report)
  assert saved == {} and 'busy' in report.logs[-2]


def test_the_job_does_nothing_without_a_service(job, monkeypatch):
  monkeypatch.delenv('QABOARD_EMBEDDINGS_URL', raising=False)
  report = Report()
  job.run(job.validate({}), report)
  assert report.counters == {} and 'QABOARD_EMBEDDINGS_URL' in report.logs[0]


def test_int8_scores_stay_close_to_exact_ones_and_ids_are_found_in_any_order():
  rng = np.random.default_rng(0)
  vectors = rng.normal(size=(2000, 512)).astype(np.float32)
  vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
  ids = rng.permutation(np.arange(10, 100_000, 7))[:2000]
  index = embeddings.Index('clip')
  # in two reads: the second one's ids interleave with the first one's
  index.add([row(int(i), v) for i, v in zip(ids[:1000], vectors[:1000])])
  index.add([row(int(i), v, minutes=1) for i, v in zip(ids[1000:], vectors[1000:])])
  query = vectors[3]
  candidates = list(ids[::-1]) + [1, 99_999_999]  # unknown ids are skipped
  ranked, scores = index.rank(candidates, query)
  assert len(ranked) == 2000 and ranked[0] == ids[3]
  exact = dict(zip(ids.tolist(), (vectors.astype(np.float16).astype(np.float32) @ query).tolist()))
  assert max(abs(exact[int(i)] - s) for i, s in zip(ranked, scores)) < 0.005
  assert np.allclose(index.vector(int(ids[1500])), vectors[1500], atol=0.01)


def test_the_service_is_called_without_the_proxy_of_the_environment(monkeypatch):
  import json
  import threading
  from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

  class Info(BaseHTTPRequestHandler):
    def do_GET(self):
      data = json.dumps({"model": "toy/colors", "dim": 4}).encode()
      self.send_response(200)
      self.send_header('Content-Length', str(len(data)))
      self.end_headers()
      self.wfile.write(data)

    def log_message(self, *args):
      pass

  server = ThreadingHTTPServer(('127.0.0.1', 0), Info)
  threading.Thread(target=server.serve_forever, daemon=True).start()
  try:
    # a site image's corporate proxy, which can't reach the service (nothing listens on port 9)
    for name in ('HTTP_PROXY', 'http_proxy', 'HTTPS_PROXY', 'https_proxy'):
      monkeypatch.setenv(name, 'http://127.0.0.1:9')
    for name in ('NO_PROXY', 'no_proxy'):
      monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('QABOARD_EMBEDDINGS_URL', f"http://127.0.0.1:{server.server_address[1]}")
    assert embeddings._call('GET', '/info') == {"model": "toy/colors", "dim": 4}
  finally:
    server.shutdown()
    server.server_close()


def smart_settings(monkeypatch, enabled=True, projects=()):
  import backend.settings
  values = {'smart_search.enabled': enabled, 'smart_search.projects': list(projects)}
  monkeypatch.setattr(backend.settings, 'setting', lambda key: values[key])
  monkeypatch.setenv('QABOARD_EMBEDDINGS_URL', 'http://embeddings:8000')


def test_admins_choose_the_projects(monkeypatch):
  smart_settings(monkeypatch, projects=['algo/*', 'isp/denoise', '!algo/synthetic*'])
  assert embeddings.for_project('algo/hdr') and embeddings.for_project('isp/denoise')
  assert not embeddings.for_project('algo/synthetic-faces') and not embeddings.for_project('isp/denoise2')
  assert not embeddings.for_project('other/algo/x')
  # exclusions alone: every other project
  smart_settings(monkeypatch, projects=['!gen/*'])
  assert embeddings.for_project('algo/hdr') and not embeddings.for_project('gen/a')
  smart_settings(monkeypatch)
  assert embeddings.for_project('any/project') and embeddings.projects_filter('ti.id') == ("", {})
  smart_settings(monkeypatch, enabled=False)
  assert not embeddings.enabled() and not embeddings.for_project('any/project')


def test_the_projects_in_sql_escape_like_s_wildcards(monkeypatch):
  smart_settings(monkeypatch, projects=['my_team/*', '!my_team/100%'])
  sql, params = embeddings.projects_filter('ti.id')
  assert 'ip.test_input_id = ti.id' in sql and 'LIKE ANY(:smart_included)' in sql and 'NOT ip.project_id LIKE ANY(:smart_excluded)' in sql
  assert params == {"smart_included": ['my\\_team/%'], "smart_excluded": ['my\\_team/100\\%']}


def test_turning_it_off_frees_the_vectors(monkeypatch):
  smart_settings(monkeypatch)
  monkeypatch.setattr(embeddings.Index, 'refresh', lambda self, force=False: None)
  embeddings.index_of('clip')
  assert embeddings._indexes
  smart_settings(monkeypatch, enabled=False)
  embeddings.enabled()
  assert not embeddings._indexes


def test_another_choice_of_projects_is_another_index(monkeypatch):
  monkeypatch.setattr(embeddings.Index, 'refresh', lambda self, force=False: None)
  smart_settings(monkeypatch)
  first = embeddings.index_of('clip')
  assert embeddings.index_of('clip') is first
  smart_settings(monkeypatch, projects=['algo/*'])
  second = embeddings.index_of('clip')
  assert second is not first and second.patterns == (('algo/*',), ())


def test_project_patterns_are_checked():
  from backend.settings import _check_project_patterns
  _check_project_patterns(['algo/*', '!gen/*', 'isp/denoise'])
  with pytest.raises(ValueError):
    _check_project_patterns(['algo/%'])
  with pytest.raises(ValueError):
    _check_project_patterns(['!'])


def test_searches_are_captions_and_blank_images_rank_last(monkeypatch):
  assert embeddings.caption_of('tree') == 'a photo of tree.'
  assert embeddings.caption_of('a cyclist in the rain.') == 'a photo of a cyclist in the rain.'
  # already the description of an image
  assert embeddings.caption_of('a blurry photo of a dog') == 'a blurry photo of a dog'
  assert embeddings.caption_of('Screenshots of the settings') == 'Screenshots of the settings'
  assert embeddings.caption_of('photographer') == 'a photo of photographer.'
  # an image as close to the caption as a blank one is: the blank one ranks lower
  monkeypatch.setenv('QABOARD_EMBEDDINGS_URL', 'http://embeddings:8000')
  vectors = {"a photo of tree.": [0.8, 0.6], "a blank, empty image.": [0, 1]}
  monkeypatch.setattr(embeddings, '_call', lambda method, path, payload=None: {"model": "clip", "dim": 2} if path == '/info'
                      else {"embeddings": [vectors[t] for t in payload['texts']]})
  index = embeddings.Index('clip')
  # 1 looks blank (close to the blank image's caption), 2 is a tree
  index.add([row(1, [0.7, 0.71]), row(2, [1, 0])])
  ids, _ = index.rank([1, 2], np.asarray(vectors["a photo of tree."]))
  assert list(ids) == [1, 2], "by the caption alone, the blank one comes first"
  ids, _ = index.rank([1, 2], embeddings.embed_text('tree')[1])
  assert list(ids) == [2, 1]
