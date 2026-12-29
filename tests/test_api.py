import unittest
import click
from pathlib import Path, PureWindowsPath
from unittest import mock


class TestBatchInfo(unittest.TestCase):
  def test_windows_project_uses_forward_slashes(self):
    from qaboard.api import batch_info
    response = mock.Mock()
    response.json.return_value = {"batches": {"default": {"outputs": {}}}}
    with mock.patch("requests.get", return_value=response) as get:
      batch_info("0123456789", "default", project=PureWindowsPath("group/subgroup/repo") / "subproject", metrics=["none"])
    self.assertEqual(get.call_args.kwargs["params"]["project"], "group/subgroup/repo/subproject")


class TestNotifyQaDatabase(unittest.TestCase):
  def setUp(self):
    # qa prints the server's refusals once per process (qaboard.auth.first_time, which sets QA_AUTH_WARNING_SHOWN):
    # what these tests make it print must not silence later tests
    # git tells the default branch, and waiting for it calls time.sleep, that they count
    for patch in (mock.patch.dict('os.environ'), mock.patch('qaboard.auth._warnings_shown', set()), mock.patch('qaboard.config.repo_default_branch', return_value='main')):
      patch.start()
      self.addCleanup(patch.stop)

  def test_failed_request_does_not_print_the_token(self):
    import io
    import requests
    from contextlib import redirect_stderr
    from qaboard.api import notify_qa_database
    response = mock.Mock()
    response.raise_for_status.side_effect = requests.HTTPError("401 Client Error")
    response.status_code, response.text = 401, "You need to be logged-in to do this."
    response.request.headers = {"Content-Type": "application/json", "Authorization": "Bearer secret-token"}
    stderr = io.StringIO()
    # the request's headers are shown with --verbose
    with mock.patch("requests.Session.post", return_value=response), redirect_stderr(stderr), mock.patch.dict("os.environ", {"QA_VERBOSE": "1"}):
      notify_qa_database(object_type="batch", share=True, batch_label="default")
    self.assertIn("Failed to update QA-Board", stderr.getvalue())
    self.assertIn("You need to be logged-in to do this.", stderr.getvalue())
    self.assertIn("Authorization", stderr.getvalue())
    self.assertNotIn("secret-token", stderr.getvalue())

  def test_the_end_of_a_run_is_tried_again(self):
    import io
    import requests
    from contextlib import redirect_stderr
    from qaboard.api import notify_qa_database
    busy, ok = mock.Mock(status_code=522, text='origin timed out'), mock.Mock(status_code=200)
    ok.json.return_value = {'id': 1}
    with mock.patch("requests.Session.post", side_effect=[busy, requests.ConnectionError('reset'), ok]) as post, \
         mock.patch("time.sleep") as sleep, redirect_stderr(io.StringIO()):
      self.assertEqual(notify_qa_database(share=True, batch_label="default", is_pending=False, is_running=False), {'id': 1})
    self.assertEqual((post.call_count, sleep.call_count), (3, 2))
    # not when it starts: `qa run` decides what to do
    with mock.patch("requests.Session.post", return_value=busy) as post, mock.patch("time.sleep"), redirect_stderr(io.StringIO()):
      notify_qa_database(share=True, batch_label="default", is_pending=True, is_running=True)
    self.assertEqual(post.call_count, 1)

  def test_the_end_of_a_run_when_nothing_answers(self):
    """How long a run's end is tried when we can't connect: seconds if the server never answered this process, minutes if it did, or in CI when the run's files are only here"""
    import io
    import requests
    from contextlib import redirect_stderr
    from qaboard._testing import reset_process_state
    from qaboard.api import notify_qa_database
    self.addCleanup(reset_process_state)
    refused = requests.ConnectionError('refused')
    ok = mock.Mock(status_code=200)
    ok.json.return_value = {'id': 1}

    def end_of_a_run(ci=False, uploads_files=True, answers=(), then_up_after=None):
      """What it returned, and for how long it tried. `then_up_after`: when the server is back, in seconds"""
      reset_process_state()
      now, answers = [0.0], list(answers)
      def sleep(seconds):
        now[0] += seconds if seconds >= 1 else 0  # not what waits for git
      def post(*args, **kwargs):
        if answers:
          return answers.pop(0)
        if then_up_after is not None and now[0] >= then_up_after:
          return ok
        raise refused
      with mock.patch("requests.Session.post", side_effect=post), mock.patch("qaboard.config.is_ci", ci), mock.patch("qaboard.config.uploads_files", uploads_files), \
           mock.patch("time.sleep", side_effect=sleep), mock.patch("time.monotonic", side_effect=lambda: now[0]), redirect_stderr(io.StringIO()) as stderr:
        for _ in range(1 + len(answers)):
          answer = notify_qa_database(share=True, batch_label="default", is_pending=False, is_running=False)
      return answer, now[0], stderr.getvalue()

    # a server that is down, and a developer who waits: a few seconds
    answer, seconds, _ = end_of_a_run()
    self.assertEqual((answer, seconds), (None, 5))
    # in CI, what isn't sent is lost
    answer, seconds, _ = end_of_a_run(ci=True)
    self.assertEqual((answer, seconds), (None, 110))
    self.assertEqual(end_of_a_run(ci=True, then_up_after=60)[0], {'id': 1})
    # in a shared storage, they are kept: each run of a batch would wait for nothing
    self.assertEqual(end_of_a_run(ci=True, uploads_files=False)[:2], (None, 5))
    # it answered before: it restarts, and we wait like for a 502 that says so
    answer, seconds, stderr = end_of_a_run(answers=[ok], then_up_after=300)
    self.assertEqual(answer, {'id': 1})
    self.assertEqual(stderr.count("QA-Board can't be reached right now: trying again for up to 10 min"), 1)
    answer, seconds, _ = end_of_a_run(answers=[ok])
    self.assertEqual((answer, seconds), (None, 600))

  def test_a_refused_public_id_is_left_to_the_server(self):
    # the public id qa chose for a run (qaboard/public_ids.py): sent again without it, the server chooses one
    import io
    import json
    from contextlib import redirect_stderr
    from qaboard.api import notify_qa_database
    refused = mock.Mock(status_code=400, text='{}')
    refused.json.return_value = {'error': "public_id must be...", 'reason': 'invalid_public_id'}
    ok = mock.Mock(status_code=200, text='{}')
    ok.json.return_value = {'id': 1, 'public_id': 'serverspublicidq'}
    with mock.patch("requests.Session.post", side_effect=[refused, ok]) as post, redirect_stderr(io.StringIO()) as stderr:
      answer = notify_qa_database(share=True, batch_label="default", is_pending=True, is_running=True, public_id='abcdefghijklmnop')
    self.assertEqual(answer, ok.json.return_value)
    sent = [json.loads(call.kwargs['data']) for call in post.call_args_list]
    self.assertEqual([body.get('public_id') for body in sent], ['abcdefghijklmnop', None])
    self.assertNotIn('Failed', stderr.getvalue())

  def test_requests_have_a_timeout(self):
    """A hung server must not block CI jobs forever"""
    from qaboard.api import notify_qa_database, get_output, batch_info, api_timeout
    self.assertGreaterEqual(api_timeout[1], 300) # uwsgi's harakiri: saving big manifests can take that long
    response = mock.Mock()
    response.json.return_value = {"batches": {"default": {"outputs": {}}}}
    with mock.patch("requests.Session.post", return_value=response) as post, mock.patch("requests.get", return_value=response) as get:
      notify_qa_database(object_type="batch", share=True, batch_label="default")
      get_output(1)
      batch_info("0123456789", "default", project="group/repo", metrics=["none"])
    self.assertEqual(post.call_args.kwargs["timeout"], api_timeout)
    self.assertEqual([c.kwargs["timeout"] for c in get.call_args_list], [api_timeout, api_timeout])

  def test_data_that_does_not_serialize(self):
    import io
    from contextlib import redirect_stderr
    from qaboard.api import notify_qa_database
    stderr = io.StringIO()
    with mock.patch("requests.Session.post") as post, redirect_stderr(stderr):
      notify_qa_database(object_type="batch", share=True, batch_label="default", data={"not-json": object()})
    post.assert_not_called()
    self.assertIn("Failed to update QA-Board", stderr.getvalue())
    self.assertIn("is not JSON serializable", stderr.getvalue())
    self.assertIn("`qa --verbose` shows what was sent", stderr.getvalue())
    # what was sent, with --verbose
    stderr = io.StringIO()
    with mock.patch("requests.Session.post") as post, redirect_stderr(stderr), mock.patch.dict("os.environ", {"QA_VERBOSE": "1"}):
      notify_qa_database(object_type="batch", share=True, batch_label="default", data={"not-json": object()})
    self.assertIn("not-json", stderr.getvalue())

  def test_results_without_nan(self):
    import json
    from collections import namedtuple
    from decimal import Decimal
    from qaboard.api import notify_qa_database
    Point = namedtuple("Point", "x y")
    data = {"nan": float("nan"), "inf": [float("-inf"), 1.5], "point": Point(1, float("nan")), "decimal": Decimal("0.5"), "pair": (1, 2)}
    with mock.patch("requests.Session.post") as post:
      post.return_value.status_code = 200
      notify_qa_database(object_type="batch", share=True, batch_label="default", data=data)
    sent = json.loads(post.call_args.kwargs["data"])["data"]
    self.assertEqual(sent, {"nan": None, "inf": [None, 1.5], "point": {"x": 1, "y": None}, "decimal": 0.5, "pair": [1, 2]})

  def test_numpy_values(self):
    try:
      import numpy as np
    except ImportError:
      self.skipTest("needs numpy")
    import json
    from qaboard.api import json_ready, makeNumpyEncoder
    data = {"array": np.array([1.5, np.nan]), "int": np.int64(3), "float": np.float32(np.inf)}
    self.assertEqual(json.dumps(json_ready(data)), '{"array": [1.5, null], "int": 3, "float": null}')
    self.assertEqual(json.dumps({"a": np.arange(2)}, cls=makeNumpyEncoder()), '{"a": [0, 1]}')


class TestNotifyRuns(unittest.TestCase):
  """`qa batch` tells QA-Board about its runs several at a time"""
  def test_in_order_the_first_alone(self):
    import threading
    from qaboard.api import notify_runs, NOTIFY_THREADS
    calls, lock = [], threading.Lock()
    def notify(**run):
      with lock:
        calls.append((run['n'], threading.current_thread().name))
      return {'id': run['n'] * 10}
    runs = [{'n': n} for n in range(20)]
    self.assertEqual(notify_runs(runs, notify=notify), [{'id': n * 10} for n in range(20)])
    # the first one before the others, from the batch's thread
    self.assertEqual(calls[0], (0, threading.current_thread().name))
    threads = {name for n, name in calls[1:]}
    self.assertTrue(all(name.startswith('qa-notify') for name in threads), threads)
    self.assertLessEqual(len(threads), NOTIFY_THREADS)
    self.assertEqual(notify_runs([], notify=notify), [])

  def test_one_after_the_other_when_the_first_failed(self):
    import threading
    from qaboard.api import notify_runs
    names = []
    def notify(**run):
      names.append(threading.current_thread().name)
      return None # e.g. refused, or no server: notify_qa_database said it
    self.assertEqual(notify_runs([{}, {}, {}], notify=notify), [None, None, None])
    self.assertEqual(names, [threading.current_thread().name] * 3)

  def test_sent_with_a_session_that_reuses_connections(self):
    from qaboard.api import notify_qa_database
    ok = mock.Mock(status_code=200)
    ok.json.return_value = {'id': 1}
    with mock.patch("requests.Session.post", return_value=ok) as post, mock.patch("requests.post") as plain:
      for _ in range(2):
        notify_qa_database(share=True, batch_label="default", is_pending=True, is_running=False)
    plain.assert_not_called()
    self.assertEqual(post.call_count, 2)


class TestServerUrl(unittest.TestCase):
  def stderr_of_qa(self, **env):
    import os
    import sys
    import subprocess
    import tempfile
    from tests.environment import outside_ci
    # outside a CI, like people's terminals: tests give CI=true when they need it
    clean_env = outside_ci(prefixes=('QABOARD_', 'QA_'), keep=['QABOARD_IGNORE_SITE'])
    # Without the defaults of an installed site package (e.g. qaboard-site-sirc gives the server's URL)
    without_site_packages = (
      "import importlib.metadata as m; entry_points = m.entry_points\n"
      "m.entry_points = lambda **kwargs: [] if kwargs.get('group', '').startswith('qaboard.') else entry_points(**kwargs)\n"
      "from qaboard.qa import main\nmain()\n"
    )
    with tempfile.TemporaryDirectory() as tmp:
      (Path(tmp) / 'qaboard.yaml').write_text("project: {name: group/repo}\n")
      process = subprocess.run(
        [sys.executable, '-c', without_site_packages, 'get', 'commit_id'],
        cwd=tmp, capture_output=True, text=True, check=True,
        # secrets files can also say where the server is
        env={**clean_env, 'QA_NO_CHECK_FOR_UPDATES': '1', 'QA_USER_SECRETS': f'{tmp}/secrets.yaml', **env},
      )
    return process.stderr

  def test_warns_without_a_server(self):
    # in CI, or with --share: else results stay local, and `qa` says it in one line
    self.assertIn('warning: No QA-Board server is set: qa uses http://localhost:5151.', click.unstyle(self.stderr_of_qa(CI='true')))
    self.assertNotIn('No QA-Board server is set', self.stderr_of_qa())

  def test_no_warning_for_a_server_on_localhost(self):
    self.assertNotIn('No QA-Board server is set', self.stderr_of_qa(CI='true', QABOARD_URL='http://localhost:5151'))


class TestResultsUrl(unittest.TestCase):
  def test_commits_outside_git_are_whole(self):
    """Bug: "<local:alice>" was cut to 10 characters, like a commit id, and the link found no commit"""
    from qaboard.api import results_url
    urls = []
    for commit in ('3f2a91c0' * 5, '<local:alice>'):
      with mock.patch('qaboard.config.commit_id', commit, create=True), mock.patch('qaboard.config.project', Path('group/repo'), create=True):
        urls.append(results_url({"batch_label": "default"}).split('/group/repo')[1])
    self.assertEqual(urls, ['/commit/3f2a91c03f', '/commit/%3Clocal%3Aalice%3E'])


class TestGetBatchStorageScript(unittest.TestCase):
  def test_requests_have_a_timeout_and_go_to_the_server_qa_uses(self):
    import os
    from qaboard.scripts import get_batch_storage
    # imported before the patches: imported under them, qaboard.results would keep the mock of default_server
    import qaboard.results  # noqa: F401
    response = mock.Mock(status_code=200)
    response.json.return_value = {"batches": {}}
    session = mock.Mock()
    session.request.return_value = response
    env = {k: v for k, v in os.environ.items() if k != 'QABOARD_HOST'}
    with mock.patch.dict(os.environ, env, clear=True), \
         mock.patch('qaboard.credentials.default_server', return_value=('https://qa.example', '$QABOARD_URL')), \
         mock.patch('qaboard.http_client._session', return_value=session), mock.patch('qaboard.results._token_for', return_value=None):
      self.assertEqual(get_batch_storage.fetch_commit('0123456789', 'group/repo'), {"batches": {}})
      # QABOARD_HOST was the script's variable, with a URL
      with mock.patch.dict(os.environ, {'QABOARD_HOST': 'http://localhost:5152'}):
        get_batch_storage.fetch_commit('0123456789', 'group/repo')
    (_, url), kwargs = session.request.call_args_list[0]
    self.assertEqual(url, 'https://qa.example/api/v1/commit/')
    self.assertTrue(kwargs['timeout'])
    self.assertEqual(session.request.call_args_list[1].args[1], 'http://localhost:5152/api/v1/commit/')


if __name__ == '__main__':
  unittest.main()
