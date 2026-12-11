"""
Exports `qa agent run --export-to NAME=FOLDER` writes (qaboard/export_agent.py): in a new folder inside the one it
was given, never outside, whatever the server says. The tests' "server" answers like backend/api/export_agents.py.
"""
import errno
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import click
from click.testing import CliRunner

from qaboard import export_agent
from qaboard.agent import Api, Settings, loop
from qaboard.export_agent import handle_export, inside, ExportRefused, parse_export_roots
from qaboard.http_client import FINAL_RETRY_DELAYS, ResultsError


class Response:
  def __init__(self, data=b'', headers=None, payload=None):
    self.data, self.headers, self.payload = data, headers or {}, payload

  def __enter__(self):
    return self

  def __exit__(self, *args):
    return False

  def iter_content(self, size):
    yield self.data

  def json(self):
    return self.payload


class FakeServer:
  """The export's endpoints: its plan, its files (by name: bytes, a Response, or an error), the report's files"""
  def __init__(self, files, report=None):
    self.files, self.calls, self.report_body = files, [], None
    self.report = report or {"0.export.csv": "to\n", "0.qa.url": "[InternetShortcut]\n"}

  def __call__(self, path, **kwargs):
    self.calls.append((path, kwargs))
    if path == 'plan':
      return Response(payload={"digest": "d", "files": [{"i": i, "to": to, "item": 0, "file": to, "region": None} for i, to in enumerate(self.files)]})
    if path == 'file':
      answer = self.files[kwargs['params']['file']]
      if isinstance(answer, Exception):
        raise answer
      return answer if isinstance(answer, Response) else Response(answer)
    if path == 'report-files':
      self.report_body = kwargs['json']
      return Response(payload={"files": self.report})
    raise AssertionError(path)


class Slow(Response):
  """A file that takes long to download: its chunks come until `until()` (at most 5s), then it ends, or fails with `error`"""
  def __init__(self, until, error=None):
    super().__init__()
    self.until, self.error = until, error

  def iter_content(self, size):
    deadline = time.monotonic() + 5
    while not self.until() and time.monotonic() < deadline:
      yield b"x"
      time.sleep(0.005)
    if self.error is not None:
      raise self.error


class FakeApi:
  """The agent's reports. `stop`: the server answers that the export was deleted. `down`: reports with these statuses fail"""
  def __init__(self, stop=False, down=(), state=None):
    self.reports, self.stop, self.down, self.state, self.ended = [], stop, down, state, []
    self.lock = threading.Lock()

  def report_end(self, request, status, **more):
    with self.lock:
      self.ended.append(status)
    return self.report(request, status, **more)

  def report(self, request, status, **more):
    with self.lock:
      self.reports.append({"id": request["id"], "status": status, **more})
    if status in self.down:
      raise ResultsError("QA-Board is restarting", status=503)
    if self.stop:
      return {"state": "deleted", "stop": True}
    return {"state": self.state or ("done" if status == 'done' else "running"), "stop": False}

  def statuses(self):
    with self.lock:
      return [r["status"] for r in self.reports]


class ExportAgentTestCase(unittest.TestCase):
  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    self.tmp = Path(tmp.name).resolve()
    self.root = self.tmp / 'exports'
    self.root.mkdir()
    self.settings = Settings(server="https://qaboard.example.com", token="qab_svc_agents-own", workdir=self.tmp / 'work', repos=(),
                             export_roots={"results": self.root})

  def request(self, **fields):
    return {"kind": "export", "id": "7", "claim_id": "claim", "project": "acme/app", "requested_by": "alice", "token": "qab_export_x",
            "name": "night review", "root": "results", "folder": "alice/acme/app/2027-04-01-night-review-0123abcd", **fields}

  def export(self, server, request=None, api=None, **kwargs):
    api = api or FakeApi()
    with mock.patch.object(export_agent.Writer, '_server', server):
      status = handle_export(request or self.request(), self.settings, api, **kwargs)
    return status, api.reports

  def test_writes_the_files_and_the_report_in_a_new_folder(self):
    server = FakeServer({"a.png": b"png", "sub/b.txt": b"text", "crop.png": Response(b"crop", {"X-QABoard-Crop": "1,2,3,4"})})
    status, reports = self.export(server)
    self.assertEqual(status, 'done')
    folder = self.root / 'alice' / 'acme' / 'app' / '2027-04-01-night-review-0123abcd'
    self.assertEqual((folder / 'a.png').read_bytes(), b"png")
    self.assertEqual((folder / 'sub' / 'b.txt').read_bytes(), b"text")
    self.assertEqual((folder / '0.export.csv').read_text(), "to\n")
    self.assertEqual(sorted(p.name for p in folder.rglob('*.part')), [])
    self.assertEqual(server.report_body, {"digest": "d", "failed": [], "crops": {"crop.png": "1,2,3,4"}})
    # the claim's token, not the agent's
    self.assertEqual(reports[-1], {"id": "7", "status": "done", "done": 3, "failed": 0, "files": 5, "bytes": 11 + len("to\n[InternetShortcut]\n"), "path": str(folder)})

  def test_files_that_failed_are_in_the_report(self):
    full = OSError(errno.ENOSPC, "No space left on device")
    server = FakeServer({"a.png": b"png", "gone.png": ResultsError("Not found", status=404), "refused.png": ResultsError("no", status=403, reason="refused_file"),
                         "bucket.png": ResultsError("bucket", status=502, body={"code": "NoSuchKey"}), "crop.png": ResultsError("outside", status=422, body={"code": "ValueError"})})
    status, reports = self.export(server)
    self.assertEqual(status, 'done')
    failed = {f["to"]: (f["step"], f["code"]) for f in server.report_body["failed"]}
    self.assertEqual(failed, {"gone.png": ("copy", "gone"), "refused.png": ("copy", "refused_file"), "bucket.png": ("download", "NoSuchKey"), "crop.png": ("crop", "ValueError")})
    self.assertEqual((reports[-1]["done"], reports[-1]["failed"]), (1, 4))
    self.assertEqual(export_agent.error_code(full), ('copy', 'ENOSPC'))
    self.assertEqual(export_agent.error_code(ResultsError("down", reason="bucket_refused")), ('download', 'Unreachable'))
    self.assertEqual(export_agent.error_code(ResultsError("403", status=403, reason="bucket_refused")), ('download', 'HTTP403'))

  def test_files_of_a_bucket_come_from_it(self):
    server = FakeServer({"a.png": Response(headers={"X-QABoard-Bucket": "1"}, payload={"url": "https://bucket.example.com/a.png?sig"})})
    def from_bucket(url, file, **kwargs):
      self.assertEqual(url, "https://bucket.example.com/a.png?sig")
      Path(file).write_bytes(b"from the bucket")
      return "sha"
    with mock.patch('qaboard.http_client.download_from_storage', side_effect=from_bucket):
      status, _ = self.export(server)
    self.assertEqual(status, 'done')
    self.assertEqual(next(self.root.rglob('a.png')).read_bytes(), b"from the bucket")

  def test_never_outside_its_folder(self):
    for folder in ('../elsewhere', '/etc', 'a/../../b', '', 'a\\..\\b'):
      status, reports = self.export(FakeServer({"a.png": b"x"}), self.request(folder=folder))
      self.assertEqual(status, 'failed', folder)
      self.assertEqual(reports[-1]["status"], 'failed')
    status, reports = self.export(FakeServer({"a.png": b"x"}), self.request(root="home"))
    self.assertEqual(status, 'failed')
    self.assertIn("--export-to", reports[-1]["message"])
    # names of files too, and links in the folder that lead out
    outside = self.tmp / 'outside'
    outside.mkdir()
    (self.root / 'alice').mkdir()
    (self.root / 'alice' / 'link').symlink_to(outside)
    with self.assertRaises(ExportRefused):
      inside(self.root, 'alice/link/x')
    server = FakeServer({"a.png": b"x", "../../escape.png": b"x", "/abs.png": b"x"})
    status, reports = self.export(server)
    self.assertEqual(status, 'done')
    self.assertEqual(sorted(f["to"] for f in server.report_body["failed"]), ["../../escape.png", "/abs.png"])
    self.assertEqual(sorted(p.name for p in self.tmp.rglob('*escape*')) + sorted(p.name for p in self.tmp.rglob('abs.png')), [])
    self.assertEqual(list(outside.iterdir()), [])

  def test_folders_that_exist_are_refused(self):
    folder = self.root / 'alice' / 'acme' / 'app' / '2027-04-01-night-review-0123abcd'
    folder.mkdir(parents=True)
    (folder / 'mine.txt').write_text("someone's")
    status, reports = self.export(FakeServer({"a.png": b"x"}))
    self.assertEqual(status, 'failed')
    self.assertIn("already exists", reports[-1]["message"])
    self.assertEqual(sorted(p.name for p in folder.iterdir()), ['mine.txt'])

  def test_stops_when_the_export_is_deleted_or_the_agent_stops(self):
    # deleted on QA-Board while it downloads: cancelled, what was written is removed
    api = FakeApi(stop=True)
    with mock.patch.object(export_agent, 'REPORT_EVERY', 0.01):
      status, reports = self.export(FakeServer({"a.png": b"x", "b.png": Slow(until=lambda: False)}), api=api)
    self.assertEqual(status, 'stopped')
    self.assertEqual(set(r["status"] for r in reports), {'running'})
    self.assertEqual(list(self.root.iterdir()), [self.root / 'alice'])
    self.assertEqual(list(self.root.rglob('*.png*')), [])
    # Ctrl+C: said failed, the folder removed
    status, reports = self.export(FakeServer({"a.png": b"x"}), should_stop=lambda: True)
    self.assertEqual(status, 'stopped')
    self.assertEqual(reports[-1]["status"], 'failed')
    self.assertEqual(list(self.root.rglob('*.png')), [])
    # deleted just as it ended: the same
    status, reports = self.export(FakeServer({"a.png": b"x"}), api=FakeApi(state='deleted'))
    self.assertEqual(status, 'stopped')
    self.assertEqual(list(self.root.rglob('*.png')), [])

  def test_says_how_far_it_is_while_a_big_file_downloads(self):
    # the server fails exports whose agent says nothing for minutes: a long download must not look like silence
    api = FakeApi()
    with mock.patch.object(export_agent, 'REPORT_EVERY', 0.01):
      status, reports = self.export(FakeServer({"big.png": Slow(until=lambda: api.statuses().count('running') >= 3)}), api=api)
    self.assertEqual(status, 'done')
    self.assertGreaterEqual(api.statuses().count('running'), 3)
    self.assertEqual(api.statuses()[-1], 'done')
    self.assertEqual((reports[-1]["done"], reports[-1]["failed"]), (1, 0))

  def test_a_failed_download_leaves_nothing_behind(self):
    import requests
    server = FakeServer({"a.png": b"x", "cut.png": Slow(until=lambda: True, error=requests.ConnectionError("reset by peer"))})
    status, reports = self.export(server)
    self.assertEqual(status, 'done')
    self.assertEqual([f["to"] for f in server.report_body["failed"]], ["cut.png"])
    self.assertEqual(list(self.root.rglob('*.part')), [])
    self.assertEqual(list(self.root.rglob('cut.png')), [])

  def test_a_written_export_stays_when_the_server_doesnt_hear_it_ended(self):
    api = FakeApi(down=('done',))
    status, reports = self.export(FakeServer({"a.png": b"x"}), api=api)
    self.assertEqual(status, 'done')
    # tried again for a while (Api.report_end), and said once
    self.assertEqual(api.ended, ['done'])
    self.assertEqual(api.statuses(), ['done'])
    self.assertEqual([p.name for p in self.root.rglob('a.png')], ['a.png'])
    # a server that failed it meanwhile (e.g. for silence) doesn't remove it either
    status, _ = self.export(FakeServer({"a.png": b"x"}), self.request(folder="alice/acme/app/other"), api=FakeApi(state='failed'))
    self.assertEqual(status, 'failed')
    self.assertTrue((self.root / 'alice' / 'acme' / 'app' / 'other' / 'a.png').exists())

  def test_failures_are_said_in_words_people_understand(self):
    def broken(writer, path, **kwargs):
      raise RuntimeError("Traceback-ish detail\nsecond line")
    status, reports = self.export(broken)
    self.assertEqual(status, 'failed')
    self.assertEqual(reports[-1]["message"], "The agent couldn't write the export: Traceback-ish detail. The full error is in its output.")
    request = self.request(name=None)
    self.assertEqual(export_agent.describe(request, self.settings), f"acme/app: export for alice → {self.root}/{request['folder']}")
    self.assertEqual(export_agent.describe(self.request(), self.settings), f"acme/app: export 'night review' for alice → {self.root}/{request['folder']}")

  def test_gives_up_when_the_first_files_all_fail(self):
    files = {f"{i}.png": ResultsError("down", status=503) for i in range(export_agent.GIVE_UP_AFTER + 10)}
    server = FakeServer(files)
    status, reports = self.export(server)
    self.assertEqual(status, 'failed')
    self.assertEqual(len([c for c in server.calls if c[0] == 'file']), export_agent.GIVE_UP_AFTER)
    self.assertIn(f"The first {export_agent.GIVE_UP_AFTER} files failed", reports[-1]["message"])
    self.assertEqual(list(self.root.rglob('*.png')), [])

  def test_the_loop_gives_exports_to_their_writer(self):
    requests = [self.request()]

    class Claims(FakeApi):
      def claim(self, busy=False):
        return requests.pop(0) if requests else None
    api = Claims()
    with mock.patch.object(export_agent, 'handle_export', return_value='done') as handled, mock.patch('qaboard.agent.time.sleep'):
      self.assertEqual(loop(self.settings, api, once=True, timeout=0), 0)
    self.assertEqual(handled.call_args.args[0]["kind"], "export")
    # an agent that only writes exports has no batch to run
    with mock.patch('qaboard.agent.time.sleep'), mock.patch('qaboard.agent.click.echo') as said:
      self.assertEqual(loop(self.settings, api, once=True, timeout=0), 0)
    self.assertEqual(said.call_args.args[0], "Nothing to do.")

  def test_what_the_agent_tells_the_server(self):
    api = Api(self.settings)
    with mock.patch.object(api, '_post', return_value={"request": None}) as post:
      api.claim()
      api.report(self.request(), 'running', done=1)
      api.report_end(self.request(), 'done', done=1)
    claim, report, end = post.call_args_list
    self.assertEqual((claim.args[1]["export_roots"], claim.args[1]["batches"]), (["results"], False))
    self.assertEqual(report.args, ("agents/exports/7/report", {"claim_id": "claim", "status": "running", "done": 1}))
    self.assertEqual((end.args[0], end.kwargs["retries"]), ("agents/exports/7/report", FINAL_RETRY_DELAYS))

  def test_export_folders_are_checked_when_the_agent_starts(self):
    self.assertEqual(parse_export_roots([f"results={self.root}"]), {"results": self.root})
    for value in ("results", f"=/{self.root}", f"bad name={self.root}", f"results={self.tmp / 'missing'}"):
      with self.assertRaises(click.BadParameter, msg=value):
        parse_export_roots([value])
    with self.assertRaises(click.BadParameter):
      parse_export_roots([f"results={self.root}", f"results={self.tmp}"])
    from qaboard.agent import run
    result = CliRunner().invoke(run, [])
    self.assertNotEqual(result.exit_code, 0)
    self.assertIn("--export-to", result.output)
    for offered in (True, None, False):
      with mock.patch.dict(os.environ, {"QABOARD_AGENT_TOKEN": "t", "QABOARD_URL": "https://qaboard.example.com"}), \
           mock.patch('qaboard.agent.loop', return_value=0) as looped, \
           mock.patch('qaboard.export_agent.offered_by', return_value=offered) as offered_by:
        result = CliRunner().invoke(run, ['--export-to', f"results={self.root}", '--workdir', str(self.tmp / 'work')])
      self.assertEqual(result.exit_code, 0, result.output)
      self.assertEqual(looped.call_args.args[0].export_roots, {"results": self.root})
      self.assertIn("exports to results=", result.output)
      self.assertEqual(offered_by.call_args.args, ("https://qaboard.example.com", "t"))
      # the server's admins didn't turn exports to team machines on: it says so, and runs all the same
      self.assertEqual("doesn't offer exports to team machines" in result.output, offered is False, result.output)

  def test_whether_the_server_offers_team_machines(self):
    """/api/v1/config's exports.destinations: storage.export_destinations, that the server's admins choose"""
    for answer, offered in (({"exports": {"destinations": ["folder", "agent"]}}, True), ({"exports": {"destinations": ["zip"]}}, False),
                            ({"storage": {}}, None), ([], None)):
      with mock.patch('qaboard.http_client.request_json', return_value=answer) as asked:
        self.assertEqual(export_agent.offered_by("https://qaboard.example.com", "t"), offered, answer)
      self.assertEqual(asked.call_args.args, ("https://qaboard.example.com", "config"))
    with mock.patch('qaboard.http_client.request_json', side_effect=ResultsError("unreachable")):
      self.assertIsNone(export_agent.offered_by("https://qaboard.example.com", "t"))


if __name__ == '__main__':
  unittest.main()
