"""backend/background.py and backend/server_timing.py"""
import threading

from flask import Flask

from backend import background, server_timing


def test_work_runs_once_per_key_and_failures_dont_stop_the_thread(monkeypatch):
  monkeypatch.setattr(background, "INLINE", False)
  started, release, done = threading.Event(), threading.Event(), []
  def slow():
    started.set()
    release.wait(5)
    done.append('slow')
  assert background.submit('slow', slow)
  assert started.wait(5)
  # the same key while it runs: not added. Another key: after it
  assert not background.submit('slow', slow)
  assert background.submit('fails', lambda: 1 / 0)
  assert background.submit('next', lambda: done.append('next'))
  release.set()
  background.wait()
  assert done == ['slow', 'next']
  # done: its key is free again
  assert background.submit('slow', lambda: done.append('again'))
  background.wait()
  assert done == ['slow', 'next', 'again']


def test_a_folder_that_doesnt_answer_holds_only_its_lane(monkeypatch):
  monkeypatch.setattr(background, "INLINE", False)
  release, done = threading.Event(), threading.Event()
  assert background.submit('share', lambda: release.wait(5), lane='disk')
  assert background.submit('query', done.set)
  assert done.wait(5) and not release.is_set()
  release.set()
  background.wait()


def test_inline_runs_in_the_caller(monkeypatch):
  monkeypatch.setattr(background, "INLINE", True)
  done = []
  background.submit('now', lambda: done.append(threading.current_thread().name))
  assert done == [threading.current_thread().name]


def test_server_timing_header():
  app = Flask(__name__)
  server_timing.register(app)

  @app.route('/timed')
  def timed_route():
    with server_timing.timed('page'):
      pass
    with server_timing.timed('store') as span:
      span['desc'] = 'built "now"; really'
    assert server_timing.recorded('page') and not server_timing.recorded('count')
    return 'ok'

  @app.route('/plain')
  def plain():
    return 'ok'

  client = app.test_client()
  header = client.get('/timed').headers['Server-Timing']
  parts = [part.strip() for part in header.split(',')]
  assert parts[0].startswith('page;dur=') and parts[1].startswith('store;dur=')
  assert parts[1].endswith(';desc="built now really"'), "a description can't break the header"
  assert 'Server-Timing' not in client.get('/plain').headers, "nothing timed, and no start of the request here"
  # outside a request: nothing is measured, nothing fails
  with server_timing.timed('job') as span:
    pass
  assert span['dur'] >= 0 and not server_timing.recorded('job')
