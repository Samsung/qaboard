"""
Tests for qaboard/disk_full.py: QA-Board emails who started a `qa batch` that runs out of disk space where nobody
watches it, because then its logs are what fail first.
"""
import io
import os
import sys
import json
import errno
import tempfile
import textwrap
import threading
import unittest
import subprocess
from pathlib import Path
from unittest import mock

import click

from qaboard._testing import reset_process_state


def enospc(filename=None):
  return OSError(errno.ENOSPC, 'No space left on device', filename)


class FullStream(io.StringIO):
  """A stream on a full disk: every write fails"""
  def write(self, data):
    raise enospc()

  def flush(self):
    raise enospc()


class Ctx:
  """What disk_full reads of click's context"""
  def __init__(self, **obj):
    self.obj = {'share': True, 'offline': False, 'dryrun': False, 'user': 'jdoe', **obj}


class TestDiskFullError(unittest.TestCase):
  def test_chain(self):
    from qaboard.disk_full import disk_full_error
    error = enospc('/storage/batch/out.json')
    self.assertIs(disk_full_error(error), error)
    self.assertIsNone(disk_full_error(OSError(errno.EACCES, 'Permission denied')))
    self.assertIsNone(disk_full_error(None))
    # ui.fail() in an `except OSError`: the SystemExit has it as context
    try:
      try:
        raise error
      except OSError:
        sys.exit(1)
    except SystemExit as e:
      self.assertIs(disk_full_error(e), error)
    quota = OSError(errno.EDQUOT, 'Disk quota exceeded')
    wrapped = RuntimeError('could not save')
    wrapped.__cause__ = quota
    self.assertIs(disk_full_error(wrapped), quota)


class TestGuardedStream(unittest.TestCase):
  def test_records_once_and_drops_the_rest(self):
    from qaboard.disk_full import GuardedStream, Watcher
    watcher = Watcher(send=mock.Mock())
    stream = GuardedStream(FullStream(), watcher, 'stdout')
    # no exception: the batch goes on
    self.assertEqual(stream.write('hello\n'), 6)
    stream.flush()
    self.assertTrue(stream.broken)
    self.assertEqual(watcher.failure['reason'], 'disk_full')
    self.assertEqual(watcher.failure['errno'], 'ENOSPC')
    self.assertEqual(watcher.failure['path'], 'stdout')
    first = dict(watcher.failure)
    stream.write('more\n')
    self.assertEqual(watcher.failure, first)

  def test_other_errors_raise(self):
    from qaboard.disk_full import GuardedStream, Watcher
    class Broken(io.StringIO):
      def write(self, data):
        raise OSError(errno.EIO, 'Input/output error')
    watcher = Watcher(send=mock.Mock())
    with self.assertRaises(OSError):
      GuardedStream(Broken(), watcher, 'stdout').write('x')
    self.assertIsNone(watcher.failure)

  def test_works_like_the_stream(self):
    from qaboard.disk_full import GuardedStream, Watcher
    with tempfile.TemporaryFile('w+') as file:
      stream = GuardedStream(file, Watcher(send=mock.Mock()), 'stdout')
      stream.write('ok\n')
      stream.flush()
      self.assertEqual(stream.fileno(), file.fileno())
      self.assertFalse(stream.isatty())
      self.assertFalse(stream.closed)
      # click would write to it instead of us
      self.assertFalse(hasattr(stream, 'buffer'))
      file.seek(0)
      self.assertEqual(file.read(), 'ok\n')


class TestWatcher(unittest.TestCase):
  def test_sends_once_when_the_command_id_is_known(self):
    from qaboard.disk_full import Watcher
    sent = []
    watcher = Watcher(send=lambda command_id, failure: sent.append((command_id, failure)))
    watcher.record(enospc(), '/storage/batch/log.txt')
    # before `qa batch` knows its id: sent then
    self.assertEqual(sent, [])
    watcher.ready('cmd-1')
    watcher.record(enospc(), '/elsewhere')
    watcher.finish()
    self.assertEqual(len(sent), 1)
    command_id, failure = sent[0]
    self.assertEqual(command_id, 'cmd-1')
    self.assertEqual(failure['path'], '/storage/batch/log.txt')
    self.assertEqual(failure['error'], 'No space left on device')

  def test_sends_right_away(self):
    """From a thread, as soon as it happens: the job may be killed before it ends"""
    from qaboard.disk_full import Watcher
    sending = threading.Event()
    watcher = Watcher(send=lambda command_id, failure: sending.set())
    watcher.ready('cmd-1')
    watcher.record(enospc(), 'stdout')
    self.assertTrue(sending.wait(5))
    watcher.finish()

  def test_the_error_that_ends_the_command(self):
    from qaboard.disk_full import Watcher
    sent = []
    watcher = Watcher(send=lambda command_id, failure: sent.append((command_id, failure)))
    watcher.finish(enospc('/storage/batch/output/metrics.json'), fallback_command_id='fallback')
    self.assertEqual(sent[0][0], 'fallback')
    self.assertEqual(sent[0][1]['path'], '/storage/batch/output/metrics.json')

  def test_nothing_without_failure(self):
    from qaboard.disk_full import Watcher
    send = mock.Mock()
    watcher = Watcher(send=send)
    watcher.ready('cmd-1')
    watcher.finish(ValueError('not about space'), fallback_command_id='fallback')
    send.assert_not_called()

  def test_send_errors_stay_out_of_the_way(self):
    from qaboard.disk_full import Watcher
    watcher = Watcher(send=mock.Mock(side_effect=ConnectionError('no server')))
    watcher.ready('cmd-1')
    watcher.record(enospc(), 'stdout')
    watcher.finish()


class TestShouldReport(unittest.TestCase):
  def test_when(self):
    from qaboard.disk_full import should_report
    not_a_tty = io.StringIO()
    with mock.patch('qaboard.config.is_ci', False):
      self.assertTrue(should_report(Ctx(), stdout=not_a_tty, environ={}))
      self.assertTrue(should_report(Ctx(), stdout=not_a_tty, environ={'QA_BATCH_COMMAND_ID': 'from-qaboard'}))
      self.assertTrue(should_report(Ctx(), stdout=not_a_tty, environ={'QA_NOTIFY': 'email'}))
      # users see the error in their terminal
      tty = mock.Mock(isatty=lambda: True)
      with mock.patch('qaboard.disk_full.isatty', lambda stream: stream is tty):
        self.assertFalse(should_report(Ctx(), stdout=tty, environ={}))
      self.assertFalse(should_report(Ctx(), stdout=not_a_tty, environ={'QA_NOTIFY': 'none'}))
      # their runs are the first command's
      self.assertFalse(should_report(Ctx(), stdout=not_a_tty, environ={'QA_BATCH_ROOT_COMMAND_ID': 'root'}))
      self.assertFalse(should_report(Ctx(), stdout=not_a_tty, environ={'QA_OPTIM_DIR': '/tmp/optim'}))
      # QA-Board doesn't know the batch
      self.assertFalse(should_report(Ctx(offline=True), stdout=not_a_tty, environ={}))
      self.assertFalse(should_report(Ctx(share=False), stdout=not_a_tty, environ={}))
      self.assertFalse(should_report(Ctx(dryrun=True), stdout=not_a_tty, environ={}))
    with mock.patch('qaboard.config.is_ci', True):
      self.assertFalse(should_report(Ctx(), stdout=not_a_tty, environ={}))


class TestWatch(unittest.TestCase):
  def setUp(self):
    reset_process_state()
    self.addCleanup(reset_process_state)

  def test_stdout_on_a_full_disk(self):
    from qaboard import disk_full
    sent = []
    previous = sys.stdout, sys.stderr
    sys.stdout = FullStream()
    try:
      with mock.patch('qaboard.disk_full.should_report', return_value=True), \
           mock.patch('qaboard.disk_full.report_to_qaboard', return_value=lambda command_id, failure: sent.append((command_id, failure))):
        with disk_full.watch(Ctx()) as watcher:
          self.assertIsNotNone(watcher)
          print('starting the batch')
          disk_full.ready('cmd-1')
          print('still going')
      self.assertIsNone(disk_full.current)
      self.assertIsInstance(sys.stdout, FullStream)
    finally:
      sys.stdout, sys.stderr = previous
    self.assertEqual([command_id for command_id, _ in sent], ['cmd-1'])

  def test_not_watched(self):
    from qaboard import disk_full
    previous = sys.stdout
    with mock.patch('qaboard.disk_full.should_report', return_value=False):
      with disk_full.watch(Ctx()) as watcher:
        self.assertIsNone(watcher)
        self.assertIs(sys.stdout, previous)
        # nothing to tell
        disk_full.ready('cmd-1')
        disk_full.on_log_error(enospc(), 'log.txt')

  def test_the_batch_log(self):
    """The batch's own log (batch_logs.py) is on the batch's storage: its errors are no longer silent"""
    from qaboard import disk_full
    from qaboard.streams import tee_std_streams
    sent = []
    with mock.patch('qaboard.disk_full.should_report', return_value=True), \
         mock.patch('qaboard.disk_full.report_to_qaboard', return_value=lambda command_id, failure: sent.append((command_id, failure))):
      with mock.patch.dict(os.environ, {'QA_BATCH_COMMAND_ID': 'from-qaboard'}):
        with disk_full.watch(Ctx()):
          with tee_std_streams(FullStream(), on_error=disk_full.on_log_error):
            print('hello')
    self.assertEqual(sent[0][0], 'from-qaboard')
    self.assertEqual(sent[0][1]['errno'], 'ENOSPC')

  def test_report(self):
    """What QA-Board gets: backend/api/batch.py failure_notification"""
    from qaboard.disk_full import report_to_qaboard
    with mock.patch('qaboard.api.notify_qa_database') as notify:
      report_to_qaboard(Ctx(batch_label='sweep'))('cmd-1', {'reason': 'disk_full', 'error': 'No space left on device'})
    kwargs = notify.call_args.kwargs
    self.assertEqual(kwargs['object_type'], 'batch')
    self.assertEqual(kwargs['batch_label'], 'sweep')
    self.assertEqual(kwargs['command'], {'cmd-1': {
      'failed': {'reason': 'disk_full', 'error': 'No space left on device'},
      'user': 'jdoe',
      'notify': {'channel': 'email'},
    }})


@unittest.skipUnless(os.path.exists('/dev/full'), "needs /dev/full")
class TestFullDisk(unittest.TestCase):
  def test_batch_with_its_output_on_a_full_disk(self):
    """
    Like a batch QA-Board starts on LSF (`bash qa_batch.sh &>> log.txt`) with the log's disk full: every write of the
    command fails. It's reported anyway, and the command isn't killed by the next print.
    """
    with tempfile.TemporaryDirectory() as tmp:
      report = Path(tmp) / 'report.json'
      script = textwrap.dedent(f"""
        import sys, json
        from unittest import mock
        import click
        from qaboard import disk_full
        from qaboard.batch_logs import saves_logs

        def send(command_id, failure):
          open({str(report)!r}, 'w').write(json.dumps([command_id, failure]))

        @click.command()
        @click.pass_context
        @saves_logs
        def batch(ctx):
          click.echo('starting')
          disk_full.ready('cmd-1')
          for i in range(1000):
            print('line', i)
          click.secho('done', err=True)

        with mock.patch('qaboard.config.is_ci', False), mock.patch('qaboard.disk_full.report_to_qaboard', return_value=send):
          batch(obj={{'share': True, 'user': 'jdoe', 'batch_dir': {tmp!r}}}, standalone_mode=False)
        # we got here: not killed by the writes that failed
        open({str(report)!r} + '.end', 'w').write('ok')
      """)
      env = {k: v for k, v in os.environ.items() if k not in ('CI', 'GITLAB_CI', 'JENKINS_URL', 'GITHUB_ACTIONS', 'QA_NOTIFY')}
      with open('/dev/full', 'w') as full:
        subprocess.run([sys.executable, '-c', script], stdout=full, stderr=full, env=env, timeout=120)
      self.assertTrue(Path(f"{report}.end").exists())
      command_id, failure = json.loads(report.read_text())
      self.assertEqual(command_id, 'cmd-1')
      self.assertEqual(failure['reason'], 'disk_full')
      self.assertEqual(failure['path'], '/dev/full')


if __name__ == '__main__':
  unittest.main()
