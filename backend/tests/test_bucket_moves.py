"""
What moves to a run's bucket when it ends, and how (backend/bucket_moves.py). With the database and a bucket:
integration_tests/test_bucket_moves.py.
"""
import os

from backend import bucket_moves, buckets


def bucket(**options):
  return buckets.Bucket(id=1, scope='p', url='s3://b/', options={"bucket": "b", **options})


def test_the_server_keeps_what_it_reads(monkeypatch):
  monkeypatch.delenv('QABOARD_INLINE_MAX', raising=False)
  b = bucket()
  for kept in ('manifest.outputs.json', 'manifest.inputs.json', 'metrics.json', 'run.json', '.qaboard-upload-0123'):
    assert bucket_moves.stays_on_server(kept, 10, b), kept
  # what grew while the run went on, and anything else, whatever its name
  for moved in ('log.txt', 'series.jsonl', 'media.jsonl', 'series.json', 'system.series.json', 'media/val/0_0.png', 'sub/metrics.json', 'old.bin', 'empty'):
    assert not bucket_moves.stays_on_server(moved, 0 if moved == 'empty' else 10, b), moved
  # operators who keep small files on their disk keep them after the run too
  monkeypatch.setenv('QABOARD_INLINE_MAX', '100')
  assert bucket_moves.stays_on_server('log.txt', 99, b) and not bucket_moves.stays_on_server('log.txt', 100, b)


def test_the_server_keeps_what_grows_while_the_run_goes_on(monkeypatch):
  monkeypatch.delenv('QABOARD_INLINE_MAX', raising=False)
  # qaboard/upload.py sends these again and again: a bucket with versions would keep each one
  for kept in ('log.txt', 'series.jsonl', 'media.jsonl', 'series.json', 'system.series.json', 'run.json'):
    assert not buckets.goes_to_bucket(bucket(), kept, 10), kept
  assert buckets.goes_to_bucket(bucket(), 'sub/system.series.json', 10)


def test_files_to_move_never_follow_links(tmp_path, monkeypatch):
  monkeypatch.delenv('QABOARD_INLINE_MAX', raising=False)
  run, outside = tmp_path / "run", tmp_path / "outside"
  (run / "media" / "val").mkdir(parents=True)
  outside.mkdir()
  (outside / "secret.txt").write_text("not the run's")
  for name in ('log.txt', 'run.json', 'manifest.outputs.json', 'media/val/0_0.png', '.qaboard-upload-' + '0' * 32):
    (run / name).write_text("x")
  os.symlink(outside, run / "linked-folder")
  os.symlink(outside / "secret.txt", run / "linked-file.txt")
  found = bucket_moves.files_to_move(run, bucket())
  assert [path for path, _ in found] == ['log.txt', 'media/val/0_0.png']
  assert all(stat[1] == 1 for _, stat in found)


def test_files_are_removed_only_if_they_are_what_was_sent(tmp_path):
  log = tmp_path / "log.txt"
  log.write_bytes(b"one\n")
  sent = bucket_moves._stat(log)
  # appended to since
  with log.open('ab') as f:
    f.write(b"two\n")
  assert not bucket_moves._remove_if_unchanged(log, sent) and log.exists()
  # replaced (a whole PUT: another file at the same path)
  sent = bucket_moves._stat(log)
  replacement = tmp_path / "new"
  replacement.write_bytes(b"one\ntwo\n")
  os.replace(replacement, log)
  assert not bucket_moves._remove_if_unchanged(log, sent) and log.exists()
  # gone already
  assert not bucket_moves._remove_if_unchanged(tmp_path / "missing", sent)
  assert bucket_moves._remove_if_unchanged(log, bucket_moves._stat(log)) and not log.exists()


def test_runs_that_failed_wait_longer_each_time():
  mover = bucket_moves.Mover()
  mover.failed(7, now=0)
  assert mover.waiting(now=1) == [7] and mover.waiting(now=bucket_moves.BACKOFF_FIRST) == []
  mover.failed(7, now=100)
  assert mover.backoff[7] == (100 + 2 * bucket_moves.BACKOFF_FIRST, 2 * bucket_moves.BACKOFF_FIRST)
  for _ in range(20):
    mover.failed(7, now=100)
  assert mover.backoff[7][1] == bucket_moves.BACKOFF_MAX
