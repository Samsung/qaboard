"""
When runs that keep their files in a bucket end, what the server kept while they ran moves there
(backend/bucket_moves.py): readable all along, nothing lost when the bucket doesn't answer, when runs start again,
continue, or are deleted meanwhile. S3 is moto's.
"""
import datetime
import json

import pytest
import requests

from .conftest import new_token, bearer
from .test_access import team, ingest, PROJECT  # noqa: F401 (fixtures)
from .test_buckets import s3, connect, storage, start_run, plan, described, keys, BIG, BUCKET  # noqa: F401 (fixtures)

LOG = b"".join(f"step {i}: loss {1 / (i + 1):.4f}\n".encode() for i in range(200))
SERIES = b'{"step": 0, "loss": 1.0}\n{"step": 1, "loss": 0.5}\n'
MEDIA = b'{"step": 0, "key": "val", "kind": "image", "path": "media/val/0_0.png"}\n'
PNG = b'\x89PNG' + b'p' * 3000
KEPT = ['manifest.outputs.json', 'metrics.json', 'run.json']


@pytest.fixture
def everything(monkeypatch, s3):
  """The default: the bucket takes all of a run's files but what the server reads"""
  monkeypatch.delenv('QABOARD_INLINE_MAX')
  return s3


def put(client, token, run_id, path, content, **params):
  return client.put(f'/api/v1/output/{run_id}/files/{path}', data=content, headers=bearer(token), query_string=params)


def running_run(team, token=None, **extra):
  """A run of an SDK that logs series and media, as `qa` sends it while it runs: (its id, its folder, its token)"""
  from backend.database import db_session
  from backend.models import Output
  token = token or new_token(team['bob'])["token"]
  run = start_run(team['bob'], token, **extra)
  # media/ goes straight to the bucket while the run goes on, the rest to the server
  answer = plan(team['bob'], token, run["id"], [described('media/val/0_0.png', PNG)]).get_json()
  signed = answer["files"]['media/val/0_0.png']
  assert requests.put(signed["url"], data=PNG, headers=signed["headers"]).status_code == 200
  for path, content in (('log.txt', LOG), ('series.jsonl', SERIES), ('media.jsonl', MEDIA)):
    assert put(team['bob'], token, run["id"], path, content, offset=0).status_code == 200
  manifest = json.dumps({"media/val/0_0.png": {"st_size": len(PNG)}, "series.jsonl": {"st_size": len(SERIES)}}).encode()
  for path, content in (('series.json', b'{"loss": {}}'), ('run.json', b'{"input": "a"}'), ('metrics.json', b'{"loss": 1}'), ('manifest.outputs.json', manifest)):
    assert put(team['bob'], token, run["id"], path, content).status_code == 200
  db_session.remove()
  return run["id"], db_session.get(Output, run["id"]).output_dir, token


def end(team, token, **extra):
  response = ingest(team['bob'], headers=bearer(token), storage="upload", is_pending=False, **extra)
  assert response.status_code == 200, response.get_json()


def output(run_id):
  from backend.database import db_session
  from backend.models import Output
  db_session.remove()
  return db_session.get(Output, run_id)


def files_in(folder):
  return sorted(p.relative_to(folder).as_posix() for p in folder.rglob('*'))


def read(client, folder, path, **headers):
  """What /s/<folder>/<path> serves: the server's file, else the bucket's (what nginx does)"""
  if (folder / path).is_file():
    content = (folder / path).read_bytes()
    if 'Range' in headers:
      start = int(headers['Range'].split('=')[1].split('-')[0])
      return content[start:]
    return content
  response = client.get('/api/v1/files/object', query_string={"path": f"{folder}/{path}"})
  assert response.status_code == 302, response.get_json()
  return requests.get(response.headers['Location'], headers=headers).content


def move(**kwargs):
  from backend import bucket_moves
  return bucket_moves.Mover().tick(**kwargs)


def test_ended_runs_move_what_the_server_kept_and_read_the_same(team, everything, client):
  from backend import bucket_moves
  assert connect(team['alice']).status_code == 200
  run_id, folder, token = running_run(team)
  # files an older client left on the server
  (folder / 'leftovers').mkdir()
  (folder / 'leftovers' / 'old.bin').write_bytes(BIG)
  # while it runs, nothing moves: the log grows on the server
  assert bucket_moves.move_run(run_id) == 'skipped' and (folder / 'log.txt').exists()
  assert keys(everything) == [f"{output(run_id).storage_url.split(f's3://{BUCKET}/', 1)[1]}media/val/0_0.png"]
  end(team, token)
  before = {path: read(team['carol'], folder, path) for path in ('log.txt', 'series.jsonl', 'media.jsonl', 'series.json', 'leftovers/old.bin')}
  tail = read(team['carol'], folder, 'log.txt', Range='bytes=4000-')

  assert move() == 1
  # the server keeps what it reads, the bucket has the rest
  assert files_in(folder) == KEPT
  prefix = output(run_id).storage_url.split(f"s3://{BUCKET}/", 1)[1]
  assert keys(everything) == sorted(f"{prefix}{path}" for path in ('log.txt', 'series.jsonl', 'media.jsonl', 'series.json', 'media/val/0_0.png', 'leftovers/old.bin'))
  # same bytes at the same URLs, ranges too
  assert {path: read(team['carol'], folder, path) for path in before} == before
  assert read(team['carol'], folder, 'log.txt', Range='bytes=4000-') == tail == LOG[4000:]
  assert read(team['carol'], folder, 'log.txt', Range='bytes=-10') == LOG[-10:]
  # who can't see the project still gets nothing
  assert team['dave'].get('/api/v1/files/object', query_string={"path": f"{folder}/log.txt"}).status_code == 403
  # the file browser lists both places
  listing = team['carol'].get(f'/s{folder}/', headers={"Accept": "application/json"}).get_json()
  assert {entry["name"]: entry.get("storage") for entry in listing["entries"]} == {
    "manifest.outputs.json": None, "metrics.json": None, "run.json": None,
    "log.txt": "bucket", "series.jsonl": "bucket", "media.jsonl": "bucket", "series.json": "bucket", "media": "bucket", "leftovers": "bucket"}
  # what the run's data says
  data = output(run_id).data
  assert data["files_moved"]["files"] == 5 and data["files_moved"]["bytes"] == len(LOG) + len(SERIES) + len(MEDIA) + len(b'{"loss": {}}') + len(BIG)
  assert data["storage_bucket"] == sum(len(c) for c in before.values()) + len(PNG) and data["storage_bucket_files"] == 6
  # the manifest the run sent stays as it was, and is never rebuilt from the folder
  manifest = (folder / 'manifest.outputs.json').read_bytes()
  with client.application.test_request_context():
    listed = output(run_id).update_manifest()
  assert (folder / 'manifest.outputs.json').read_bytes() == manifest
  assert listed["media/val/0_0.png"] == {"st_size": len(PNG)} and listed["leftovers/old.bin"] == {"st_size": len(BIG)} and 'log.txt' not in listed
  assert team['carol'].get(f'/api/v1/output/{run_id}/manifest').get_json() == json.loads(manifest)
  # nothing more to do
  assert move() == 0 and bucket_moves.move_run(run_id) == 'skipped'


def test_runs_without_a_bucket_keep_their_files(team, everything):
  token = new_token(team['bob'])["token"]
  run = start_run(team['bob'], token)
  assert put(team['bob'], token, run["id"], 'log.txt', LOG, offset=0).status_code == 200
  end(team, token)
  assert move() == 0
  assert (output(run["id"]).output_dir / 'log.txt').read_bytes() == LOG and keys(everything) == []


def test_files_stay_when_the_bucket_doesnt_answer(team, everything, monkeypatch):
  from backend import bucket_moves, buckets
  assert connect(team['alice']).status_code == 200
  run_id, folder, token = running_run(team)
  end(team, token)
  upload = buckets.upload_file

  def unreachable(*args, **kwargs):
    raise buckets.BucketError("The project's bucket refused the file: EndpointConnectionError", 'bucket_refused', 502)

  monkeypatch.setattr(buckets, 'upload_file', unreachable)
  mover = bucket_moves.Mover()
  assert mover.tick() == 0
  assert files_in(folder) == sorted([*KEPT, 'log.txt', 'series.jsonl', 'media.jsonl', 'series.json'])
  assert 'files_moved' not in output(run_id).data and run_id in mover.waiting(0)
  # it waits, then is tried again
  monkeypatch.setattr(buckets, 'upload_file', upload)
  assert mover.tick() == 0
  mover.backoff.clear()
  assert mover.tick() == 1 and files_in(folder) == KEPT
  assert read(team['carol'], folder, 'log.txt') == LOG


def test_a_move_cut_short_finishes_next_time(team, everything, monkeypatch):
  """The worker is killed after sending some files: they are in both places, then the next pass finishes"""
  from backend import bucket_moves
  assert connect(team['alice']).status_code == 200
  run_id, folder, token = running_run(team)
  end(team, token)
  sent = []
  upload = bucket_moves._upload

  def killed_after_two(*args):
    if len(sent) == 2:
      raise KeyboardInterrupt
    sent.append(args[1])
    return upload(*args)

  monkeypatch.setattr(bucket_moves, '_upload', killed_after_two)
  with pytest.raises(KeyboardInterrupt):
    bucket_moves.move_run(run_id)
  assert len(sent) == 2 and all(key in keys(everything) for key in sent)
  assert 'log.txt' in files_in(folder) and 'files_moved' not in output(run_id).data
  monkeypatch.setattr(bucket_moves, '_upload', upload)
  assert bucket_moves.move_run(run_id) == 'moved' and files_in(folder) == KEPT
  assert read(team['carol'], folder, 'log.txt') == LOG


def test_a_run_that_starts_again_during_a_move_keeps_nothing_of_it(team, everything, monkeypatch):
  from backend import bucket_moves
  assert connect(team['alice']).status_code == 200
  run_id, folder, token = running_run(team)
  end(team, token)
  upload = bucket_moves._upload

  def restarted_meanwhile(*args):
    etag = upload(*args)
    if not restarted_meanwhile.done:
      restarted_meanwhile.done = True
      # `qa run` again: the server cleans the run's folder and its prefix in the bucket
      start_run(team['bob'], token)
    return etag

  restarted_meanwhile.done = False
  monkeypatch.setattr(bucket_moves, '_upload', restarted_meanwhile)
  assert bucket_moves.move_run(run_id) == 'skipped'
  # neither the previous attempt's files, nor what the move sent of them
  assert keys(everything) == [] and files_in(folder) == []
  assert output(run_id).is_pending and 'files_moved' not in output(run_id).data


def test_a_run_that_continues_after_its_files_moved_has_its_whole_log(team, everything):
  from backend import bucket_moves
  assert connect(team['alice']).status_code == 200
  run_id, folder, token = running_run(team)
  end(team, token)
  assert move() == 1 and not (folder / 'log.txt').exists()
  # --keep-previous, resume=True: the server keeps its files, and says it moves them again when it ends
  start_run(team['bob'], token, keep_previous=True)
  assert 'files_moved' not in output(run_id).data
  # until the client sends the log, its URL has what the bucket has
  assert read(team['carol'], folder, 'log.txt') == LOG
  # the client appends at the end of what it sent: the server has nothing, so it sends the file whole (qaboard/upload.py _append)
  more = b"resumed\nstep 200: loss 0.0049\n"
  response = put(team['bob'], token, run_id, 'log.txt', more, offset=len(LOG))
  assert response.status_code == 409 and response.get_json()["reason"] == 'offset_mismatch' and response.get_json()["size"] == 0
  assert put(team['bob'], token, run_id, 'log.txt', LOG + more).status_code == 200
  # the server's file wins over the bucket's older copy
  assert read(team['carol'], folder, 'log.txt') == LOG + more
  assert bucket_moves.move_run(run_id) == 'skipped'
  end(team, token)
  assert move() == 1 and files_in(folder) == KEPT
  assert read(team['carol'], folder, 'log.txt') == LOG + more


def test_a_run_that_continues_during_a_move_keeps_its_files(team, everything, monkeypatch):
  from backend import bucket_moves
  assert connect(team['alice']).status_code == 200
  run_id, folder, token = running_run(team)
  end(team, token)
  upload = bucket_moves._upload

  def continued_meanwhile(*args):
    etag = upload(*args)
    if not continued_meanwhile.done:
      continued_meanwhile.done = True
      start_run(team['bob'], token, keep_previous=True)
      assert put(team['bob'], token, run_id, 'log.txt', b"more\n", offset=len(LOG)).status_code == 200
    return etag

  continued_meanwhile.done = False
  monkeypatch.setattr(bucket_moves, '_upload', continued_meanwhile)
  assert bucket_moves.move_run(run_id) == 'skipped'
  # the server's files stay as they are, appended to
  assert (folder / 'log.txt').read_bytes() == LOG + b"more\n" and 'series.jsonl' in files_in(folder)
  monkeypatch.setattr(bucket_moves, '_upload', upload)
  end(team, token)
  assert move() == 1 and read(team['carol'], folder, 'log.txt') == LOG + b"more\n"


def test_runs_failed_for_being_silent_move_too(team, everything, monkeypatch):
  """Their client may be gone: the server moves their files all the same"""
  from backend import clock, config, heartbeats
  assert connect(team['alice']).status_code == 200
  run_id, folder, token = running_run(team, heartbeat=True)
  monkeypatch.setattr(config, 'silent_run_timeout_minutes', 10)
  assert heartbeats.fail_silent_runs(now=clock.utcnow() + datetime.timedelta(hours=1)) == 1
  assert output(run_id).is_failed and not output(run_id).is_pending
  assert move() == 1 and files_in(folder) == KEPT and read(team['carol'], folder, 'log.txt') == LOG


def test_deleting_runs_whose_files_moved_deletes_them_in_the_bucket(team, everything):
  from backend.database import db_session
  assert connect(team['alice']).status_code == 200
  run_id, folder, token = running_run(team)
  end(team, token)
  assert move() == 1
  prefix = output(run_id).storage_url.split(f"s3://{BUCKET}/", 1)[1]
  # soft: what the manifest lists, like on the server: the log and what isn't an output stay
  run = output(run_id)
  run.delete(soft=True)
  db_session.commit()
  assert keys(everything) == sorted(f"{prefix}{path}" for path in ('log.txt', 'media.jsonl', 'series.json'))
  assert run.data["storage_bucket"] == len(LOG) + len(MEDIA) + len(b'{"loss": {}}') and run.data["storage_bucket_files"] == 3
  run.delete(soft=False)
  db_session.commit()
  assert keys(everything) == [] and not folder.exists()


def test_hard_deletes_delete_what_soft_deletes_left_in_the_bucket(team, everything):
  from backend.database import db_session
  from .test_jobs import run_jobs
  assert connect(team['alice']).status_code == 200
  run_id, folder, token = running_run(team)
  end(team, token)
  assert move() == 1
  run = output(run_id)
  run.delete(soft=True)
  db_session.commit()
  assert len(keys(everything)) == 3
  response = team['root'].post('/api/v1/admin/jobs', json={"kind": "hard_delete", "params": {"projects": [PROJECT], "runs": "deleted"}})
  assert response.status_code == 201, response.get_json()
  run_jobs()
  assert output(run_id) is None and keys(everything) == []


def test_runs_deleted_during_a_move_leave_nothing_in_the_bucket(team, everything, monkeypatch):
  from backend import bucket_moves
  from backend.database import db_session
  from sqlalchemy import text
  assert connect(team['alice']).status_code == 200
  run_id, folder, token = running_run(team)
  end(team, token)
  assert keys(everything) != []
  upload = bucket_moves._upload

  def deleted_meanwhile(*args):
    etag = upload(*args)
    if not deleted_meanwhile.done:
      deleted_meanwhile.done = True
      # what Output.delete did in another process, the bucket's files first (it waits for moves: not in this thread)
      from backend import buckets
      buckets.delete_run_files(output(run_id).storage_url, PROJECT)
      db_session.execute(text("UPDATE outputs SET deleted = true WHERE id = :id"), {"id": run_id})
      db_session.commit()
    return etag

  deleted_meanwhile.done = False
  monkeypatch.setattr(bucket_moves, '_upload', deleted_meanwhile)
  assert bucket_moves.move_run(run_id) == 'skipped'
  assert keys(everything) == []


def test_servers_without_buckets_dont_look_for_runs_to_move(team, everything, monkeypatch):
  from backend import bucket_moves

  def queried(*args, **kwargs):
    raise AssertionError("no query without buckets")

  monkeypatch.setattr(bucket_moves, 'candidates', queried)
  assert move() == 0


def test_files_are_locked_for_writing_like_appends_do(team, everything, monkeypatch):
  """On NFS, Linux emulates flock with POSIX locks: an exclusive one needs a descriptor open for writing"""
  import errno
  import fcntl
  import os
  from backend import bucket_moves
  assert connect(team['alice']).status_code == 200
  run_id, folder, token = running_run(team)
  end(team, token)
  flock = fcntl.flock

  def like_nfs(fd, operation):
    if operation & fcntl.LOCK_EX and fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDONLY:
      raise OSError(errno.EBADF, os.strerror(errno.EBADF))
    return flock(fd, operation)

  monkeypatch.setattr(bucket_moves.fcntl, 'flock', like_nfs)
  assert move() == 1 and files_in(folder) == KEPT


@pytest.mark.parametrize("where", ['open', 'flock'])
def test_files_the_server_can_never_remove_stop_the_move_for_good(team, everything, monkeypatch, caplog, where):
  import errno
  import os
  from backend import bucket_moves
  assert connect(team['alice']).status_code == 200
  run_id, folder, token = running_run(team)
  end(team, token)
  error = OSError(errno.EACCES, os.strerror(errno.EACCES)) if where == 'open' else OSError(errno.EBADF, os.strerror(errno.EBADF))

  real = getattr(bucket_moves.os if where == 'open' else bucket_moves.fcntl, where)

  def refused(*args, **kwargs):
    # os.open is everyone's: only the mover's (O_NOFOLLOW)
    if where == 'open' and not args[1] & os.O_NOFOLLOW:
      return real(*args, **kwargs)
    raise error

  mover = bucket_moves.Mover()
  with monkeypatch.context() as patched:
    patched.setattr(bucket_moves.os if where == 'open' else bucket_moves.fcntl, where, refused)
    assert mover.tick() == 0
  # the files stay where they are, the run says why, and isn't tried again
  assert 'log.txt' in files_in(folder) and read(team['carol'], folder, 'log.txt') == LOG
  moved = output(run_id).data["files_moved"]
  assert moved["skipped"] == 'cant_remove' and moved["at"]
  assert output(run_id).data["storage_bucket_files"] >= 1
  assert [r for r in caplog.records if r.levelname == 'WARNING' and "don't move" in r.getMessage()]
  assert bucket_moves.candidates() == [] and mover.backoff == {}
  # a run that continues moves again when it ends
  start_run(team['bob'], token, keep_previous=True)
  assert 'files_moved' not in output(run_id).data
  end(team, token)
  assert move() == 1 and files_in(folder) == KEPT


def test_runs_whose_bucket_is_gone_wait_for_one(team, everything):
  from backend import bucket_moves
  assert connect(team['alice']).status_code == 200
  run_id, folder, token = running_run(team)
  end(team, token)
  bucket = storage(team['alice'])["buckets"][0]
  response = team['alice'].delete(f'/api/v1/project/storage/{bucket["id"]}', query_string={"scope": PROJECT, "force": "1"})
  assert response.status_code == 200, response.get_json()
  assert bucket_moves.move_run(run_id) == 'skipped'
  assert output(run_id).data["files_moved"]["skipped"] == 'no_bucket' and 'log.txt' in files_in(folder)
  assert bucket_moves.candidates() == []
  # connected again: its runs move
  assert connect(team['alice']).status_code == 200
  assert 'files_moved' not in output(run_id).data
  assert move() == 1 and files_in(folder) == KEPT and read(team['carol'], folder, 'log.txt') == LOG
