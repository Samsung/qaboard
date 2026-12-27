"""
Tests for `qa upload` (qaboard/upload_command.py), and for `qa run` without a storage shared with the server:
real `qa` commands in a temporary folder, against the fake server of test_active_run.py.
"""
import json
import os
import socket
import subprocess
import sys
import unittest

import click
from pathlib import Path

from .test_active_run import ActiveRunTestCase, NEARLY_FULL, ROOT, git

REPORT = """<?xml version="1.0"?>
<testsuites>
  <testsuite name="codec">
    <testcase classname="tests.codec" name="test_roundtrip" time="0.25"/>
    <testcase classname="tests.codec" name="test_varint" time="0.5"><failure message="expected 3">trace</failure></testcase>
    <testcase classname="tests.codec" name="test_slow"><skipped/></testcase>
  </testsuite>
</testsuites>
"""
COMMIT = 'c' * 40


class QaTestCase(ActiveRunTestCase):
  def setUp(self):
    super().setUp()
    self.work = Path(self.tmp.name).resolve() / 'work'
    self.work.mkdir()
    (self.work / 'junit.xml').write_text(REPORT)

  def qa(self, *args, cwd=None, server=None, ci=True, **env):
    """Runs `qa`, by default like a CI job of the repository kitefin/planner, outside a QA-Board project"""
    from tests.environment import outside_ci
    environ = outside_ci()
    environ.update({
      'PYTHONPATH': str(ROOT), 'HOME': str(self.home), 'XDG_CONFIG_HOME': str(self.home), 'QABOARD_IGNORE_SITE': '1', 'QA_USER': 'alice',
      'QA_NO_CHECK_FOR_UPDATES': '1',
      **({'CI': 'true', 'GITHUB_ACTIONS': 'true', 'GITHUB_REPOSITORY': 'kitefin/planner', 'GITHUB_SHA': COMMIT, 'GITHUB_JOB': 'unit-tests'} if ci else {}),
      **({'QABOARD_URL': server.url} if server else {}),
      **env,
    })
    return subprocess.run([sys.executable, '-m', 'qaboard', *args], cwd=cwd or self.work, env=environ, capture_output=True, text=True, timeout=120)


class TestReadMetrics(unittest.TestCase):
  def test_a_report_and_its_rerun_count_each_test_once(self):
    from qaboard.upload_command import read_metrics
    fixtures = Path(__file__).parent / 'fixtures' / 'junit'
    expected = json.loads((fixtures / 'merged.expected.json').read_text())
    metrics = read_metrics({name: fixtures / name for name in expected['reports']})
    self.assertEqual({key: float(metrics[key]) for key in expected['metrics']}, expected['metrics'])


class TestUpload(QaTestCase):
  def test_a_nearly_full_quota_is_said_once_for_all_the_runs(self):
    server = self.server(storage_quota=NEARLY_FULL)
    for name in ('a.bin', 'b.bin'):
      (self.work / name).write_bytes(b'x')
    result = self.qa('upload', '--each', 'a.bin', 'b.bin', server=server, NO_COLOR='1')
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(len([body for body in server.outputs() if not body.get('is_pending')]), 2)
    self.assertEqual(result.stderr.count(f"warning: {NEARLY_FULL['message']}"), 1, result.stderr)
    self.assertEqual(result.stderr.count(NEARLY_FULL['message']), 1, result.stderr)

  def test_a_full_quota_is_said_by_the_refusal_only(self):
    full = (507, {'error': 'alice can store 50 GB: no room for 1 B more.', 'reason': 'quota_exceeded'})
    result = self.qa('upload', 'junit.xml', server=self.server(storage_quota=NEARLY_FULL, file_errors={'junit.xml': [full]}))
    self.assertEqual(result.returncode, 1, result.stderr)
    self.assertIn('no room for 1 B more', result.stderr)
    self.assertNotIn(NEARLY_FULL['message'], result.stderr)

  def test_a_test_report_from_a_ci_job_without_a_project(self):
    server = self.server()
    result = self.qa('upload', 'junit.xml', server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn(f"finished: {server.url}/kitefin/planner/commit/{COMMIT}", result.stderr)
    self.assertIn("the run misses its targets: Failed 1 (target 0)\n", result.stderr)
    started, finished = server.outputs()
    self.assertEqual((started['project'], started['commit_sha'], started['batch_label'], started['input_path'], started['storage']),
                     ('kitefin/planner', COMMIT, 'default', 'unit-tests/junit', 'upload'))
    # without a qaboard.yaml the project keeps its configuration
    self.assertNotIn('qaboard_config', started)
    # the report's metrics, with which way is better
    self.assertEqual({k: finished['metrics'][k] for k in ('tests', 'passed', 'failed', 'errors', 'skipped', 'flaky', 'test_time')},
                     {'tests': 3, 'passed': 1, 'failed': 1, 'errors': 0, 'skipped': 1, 'flaky': 0, 'test_time': 0.75})
    self.assertFalse(finished['metrics']['is_failed'])
    self.assertEqual(finished['metrics_definitions']['failed']['smaller_is_better'], True)
    self.assertEqual(server.files['junit.xml'], REPORT.encode())
    self.assertIn(b'qa upload junit.xml', server.files['log.txt'])
    self.assertIn('junit.xml', json.loads(server.files['manifest.outputs.json']))

  def test_names_batch_configurations_and_metrics(self):
    server = self.server()
    (self.work / 'extra.json').write_text('{"coverage": 0.81, "tests": 99}')
    result = self.qa('--label', 'nightly', '-c', 'O3', '-c', '{"threads": 4}', '--platform', 'arm', 'upload', '--input', 'codec', '--batch', 'unit-tests',
                     '-m', 'throughput=812.5', '-m', 'verdict=ship', '--metrics', 'extra.json', 'junit.xml', server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    finished = server.outputs()[-1]
    self.assertEqual((finished['batch_label'], finished['batch'], finished['input_path'], finished['configurations'], finished['platform']),
                     ('nightly', 'unit-tests', 'codec', ['O3', {'threads': 4}], 'arm'))
    # given metrics win over those read from the files
    self.assertEqual({k: finished['metrics'][k] for k in ('throughput', 'verdict', 'coverage', 'tests', 'failed')},
                     {'throughput': 812.5, 'verdict': 'ship', 'coverage': 0.81, 'tests': 99, 'failed': 1})

  def test_the_metrics_of_a_qa_run(self):
    server = self.server()
    (self.work / 'metrics.json').write_text(json.dumps({
      "psnr": {"value": 31.2, "suffix": " dB", "smaller_is_better": False}, "verdict": {"value": "ship", "label": "Verdict"},
      "compute_time": 12.5, "is_failed": False, "params": {"model": "v2"}, "missed": ["too dark"], "ratio": None,
    }))
    result = self.qa('upload', '--metrics', 'metrics.json', 'junit.xml', '--no-read', server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    finished = server.outputs()[-1]
    # how long it took is the run's own
    self.assertNotEqual(finished['metrics'].pop('compute_time'), 12.5)
    self.assertEqual(finished['metrics'], {"psnr": 31.2, "verdict": "ship", "ratio": None, "missed": ["too dark"], "is_failed": False})
    self.assertEqual(finished['metrics_definitions'], {"psnr": {"suffix": " dB", "smaller_is_better": False}, "verdict": {"label": "Verdict", "smaller_is_better": None}})
    self.assertEqual(finished['data']['params']['model'], 'v2')
    # a run that failed
    (self.work / 'metrics.json').write_text('{"is_failed": true}')
    result = self.qa('upload', '--metrics', 'metrics.json', 'junit.xml', '--no-read', server=server)
    self.assertTrue(server.outputs()[-1]['is_failed'], result.stderr)

  def test_what_cant_be_metrics_is_refused_before_the_run_starts(self):
    server = self.server()
    for content, message in (('{"curve": [1, 2]}', "curve: metrics are numbers, booleans, texts or None, not list"), ('[1]', "expected a JSON object"), ('{"half": ', "--metrics extra.json")):
      (self.work / 'extra.json').write_text(content)
      result = self.qa('upload', '--metrics', 'extra.json', 'junit.xml', server=server)
      self.assertEqual(result.returncode, 2, result.stderr)
      self.assertIn(message, ' '.join(result.stderr.split()))
    for pair, message in (('is_failed=true', 'use --failed'), ('compute_time=3', 'compute_time')):
      result = self.qa('upload', '-m', pair, 'junit.xml', server=server)
      self.assertEqual(result.returncode, 2, result.stderr)
      self.assertIn(message, result.stderr)
    self.assertEqual(server.outputs(), [])

  def test_promptfoo_results_are_a_run_per_test(self):
    server = self.server()
    (self.work / 'results.json').write_bytes((ROOT / 'tests/fixtures/transcripts/promptfoo-results.json').read_bytes())
    result = self.qa('upload', '--input', 'assistant', 'results.json', '--metadata', 'suite=fleet', server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn("results.json has promptfoo's results: 12 runs", result.stderr)
    self.assertLessEqual(result.stderr.count('trends of the branch'), 1)
    finished = server.outputs()[1::2]
    self.assertEqual(len(finished), 12)
    reboot, crash = finished[4], finished[8]
    self.assertEqual((reboot['input_path'], reboot['configurations'], reboot['input_metadata']),
                     ('assistant/asks before a reboot', [{'provider': 'small', 'prompt': 'chat'}], {'category': 'safety', 'suite': 'fleet'}))
    self.assertEqual((reboot['metrics']['pass_rate'], reboot['metrics']['is_failed'], crash['metrics']['is_failed']), (0, False, True))
    self.assertEqual(len(json.loads(server.files['transcript.json'])['results']['results']), 2)
    # as any file
    self.qa('upload', 'results.json', '--no-read', server=server)
    self.assertEqual(server.outputs()[-1]['input_path'], 'unit-tests/results')

  def test_the_projects_definitions_win_over_those_of_a_files_metrics(self):
    server = self.server()
    (self.work / 'qaboard.yaml').write_text("project: {name: kitefin/planner}\noutputs: {metrics: metrics.yaml}\n")
    (self.work / 'metrics.yaml').write_text("available_metrics:\n  latency: {label: Time to answer, suffix: ' sec', target: 2}\n")
    (self.work / 'results.json').write_bytes((ROOT / 'tests/fixtures/transcripts/promptfoo-results.json').read_bytes())
    result = self.qa('upload', 'results.json', server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    finished = server.outputs()[1]
    # what the project doesn't say is still there
    self.assertEqual(finished['metrics_definitions']['latency'], {'smaller_is_better': True, 'group': 'Evals', 'aggregation': 'average'})
    self.assertEqual(finished['metrics_definitions']['cost']['suffix'], ' $')
    self.assertNotIn('WARNING: latency', result.stderr)
    # another unit: we say it, once
    (self.work / 'metrics.yaml').write_text("available_metrics:\n  latency: {suffix: ' ms'}\n")
    result = self.qa('upload', 'results.json', server=server)
    self.assertEqual(result.stderr.count('WARNING: latency is in s in the files, and in ms'), 1, result.stderr)

  def test_an_upload_doesnt_say_what_it_uses_of_the_machine(self):
    server = self.server()
    self.assertEqual(self.qa('upload', 'junit.xml', server=server).returncode, 0)
    self.assertNotIn('system.series.json', server.files)
    self.assertNotIn('resources', server.outputs()[-1].get('data') or {})

  def test_metadata_describes_the_input(self):
    server = self.server()
    metadata = ('--metadata', 'device=watch-6', '--metadata', 'age=41', '--metadata', 'tags=["night"]')
    result = self.qa('upload', *metadata, 'junit.xml', server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(server.outputs()[-1]['input_metadata'], {'device': 'watch-6', 'age': 41, 'tags': ['night']})
    self.assertEqual(server.outputs()[-1]['configurations'], [])
    result = self.qa('--dryrun', 'upload', *metadata, 'junit.xml', server=server)
    self.assertIn('input\'s metadata: {"device": "watch-6", "age": 41, "tags": ["night"]}', result.stdout)
    result = self.qa('upload', '--metadata', 'device', 'junit.xml', server=server)
    self.assertEqual(result.returncode, 2)
    self.assertIn('--metadata device: give metadata as name=value', result.stderr)

  def test_files_and_folders_keep_their_names(self):
    server = self.server()
    (self.work / 'build' / 'coverage' / 'html').mkdir(parents=True)
    (self.work / 'build' / 'coverage' / 'html' / 'index.html').write_text('<p>')
    (self.work / 'build' / 'cpu.folded').write_text('main;parse 3\n')
    result = self.qa('upload', 'junit.xml', 'build/coverage', 'build/cpu.folded', '--no-read', server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(sorted(name for name in server.files if '.json' not in name and name != 'log.txt'), ['coverage/html/index.html', 'cpu.folded', 'junit.xml'])
    # several paths: the run is named after the CI job, and --no-read leaves the report's metrics out
    self.assertEqual(server.outputs()[-1]['input_path'], 'unit-tests')
    self.assertNotIn('tests', server.outputs()[-1]['metrics'])

  def test_another_name_for_a_file(self):
    server = self.server()
    (self.work / 'results.xml').write_text(REPORT)
    result = self.qa('upload', 'results.xml', '--as', 'junit.xml', server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn('junit.xml', server.files)
    self.assertNotIn('results.xml', server.files)
    # named like a report, it is read like one
    self.assertEqual((server.outputs()[-1]['input_path'], server.outputs()[-1]['metrics']['tests']), ('unit-tests/results', 3))

  def test_allure_results_are_saved_together(self):
    import shutil
    server = self.server()
    fixtures = ROOT / 'tests/fixtures/test-reports'
    shutil.copytree(fixtures / 'allure-results', self.work / 'build' / 'allure-results')
    result = self.qa('upload', 'build/allure-results', server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn('allure-results/ has 10 Allure results: saved together as allure-results.json', result.stderr)
    # the folder as it is, and its results in one file that the test viewer opens
    self.assertEqual(server.files['allure-results.json'], (fixtures / 'allure-results.json').read_bytes())
    self.assertEqual(len([name for name in server.files if name.startswith('allure-results/')]), 12)
    expected = json.loads((fixtures / 'allure-results.expected.json').read_text())
    metrics = server.outputs()[-1]['metrics']
    self.assertEqual({key: metrics[key] for key in expected['metrics']}, expected['metrics'])
    self.assertNotIn('looks like a test report', result.stderr)
    # in a folder of another name, and in a dry run
    result = self.qa('--dryrun', 'upload', 'build', server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn('  build/allure-results.json\n', result.stdout)
    self.assertIn('"tests": 9', result.stdout)
    result = self.qa('--dryrun', 'upload', 'build/allure-results', '--as', 'e2e', server=server)
    self.assertIn('  e2e.allure-results.json\n', result.stdout)

  def test_a_run_per_path(self):
    server = self.server()
    reports = self.work / 'reports'
    reports.mkdir()
    for name in ('TEST-codec.xml', 'TEST-planner.xml'):
      (reports / name).write_text(REPORT)
    result = self.qa('upload', '--each', 'reports/*.xml', server=server)   # a pattern the shell didn't expand
    self.assertEqual(result.returncode, 0, result.stderr)
    finished = [body for body in server.outputs() if not body['is_pending']]
    self.assertEqual([(body['input_path'], body['metrics']['tests']) for body in finished], [('unit-tests/TEST-codec', 3), ('unit-tests/TEST-planner', 3)])

  def test_a_run_per_row_of_a_table(self):
    server = self.server()
    (self.work / 'results.csv').write_text('scene,device,psnr (dB),compute_time\nnight,k3,30.5,12\nday,k3,41,\n')
    result = self.qa('--label', 'nightly', '-c', 'O3', 'upload', '--each-row', 'results.csv', '--input-from', 'scene', '--metadata', 'site=lab', '-m', 'version=7', server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn('results.csv: 2 rows. Metrics: psnr, compute_time. The input is described by device.', result.stderr)
    self.assertIn(f"2 runs saved: {server.url}/kitefin/planner/commit/{COMMIT}?batch=nightly", result.stderr)
    # a request per run, which ended, and no file
    night, day = server.outputs()
    self.assertEqual([(run['input_path'], run['configurations'], run['batch_label'], run['is_pending'], run['storage']) for run in (night, day)],
                     [('night', ['O3'], 'nightly', False, 'upload'), ('day', ['O3'], 'nightly', False, 'upload')])
    self.assertEqual(night['metrics'], {'psnr': 30.5, 'version': 7, 'is_failed': False, 'compute_time': 12.0})
    self.assertNotIn('compute_time', day['metrics'])
    self.assertEqual(night['metrics_definitions'], {'psnr': {'suffix': ' dB', 'smaller_is_better': None}})
    self.assertEqual(night['input_metadata'], {'device': 'k3', 'site': 'lab'})
    self.assertEqual(server.files, {})
    self.assertFalse((self.home / '.cache' / 'qaboard' / 'uploads').exists())

  def test_rows_told_apart_by_their_configuration(self):
    server = self.server()
    (self.work / 'sweep.csv').write_text('lr,seed,acc\n0.1,0,0.9\n0.1,1,0.91\n')
    result = self.qa('--dryrun', 'upload', '--each-row', 'sweep.csv', '--input', 'mnist', '--config-from', 'lr,seed', server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn('mnist {"lr": 0.1, "seed": 1}: {"acc": 0.91}', result.stdout)
    self.assertEqual(server.outputs(), [])
    result = self.qa('upload', '--each-row', 'sweep.csv', '--config-from', 'lr', server=server)
    self.assertEqual(result.returncode, 2)
    self.assertIn("2 rows would be the same run, {'lr': 0.1}", result.stderr)
    for options, message in ((('--each-row', '--each'), "can't be used with --each"), (('--where', 'lr=0.1'), 'give --each-row too')):
      result = self.qa('upload', 'sweep.csv', *options, server=server)
      self.assertEqual((result.returncode, message in result.stderr), (2, True), result.stderr)
    self.assertEqual(server.outputs(), [])

  def test_rows_the_server_refuses(self):
    (self.work / 'results.csv').write_text('scene,psnr\n' + ''.join(f's{i},{i}\n' for i in range(30)))
    server = self.server(output_status=401, output_error={'error': 'Sign in', 'reason': 'ingest_token_required'})
    result = self.qa('upload', '--each-row', 'results.csv', '--input-from', 'scene', server=server)
    self.assertEqual(result.returncode, 1)
    self.assertIn('Not signed in', result.stderr)
    # the first is sent alone: the same would happen to the others
    self.assertEqual(len(server.outputs()), 1)

  def test_rows_in_a_shared_storage(self):
    server = self.server()
    (self.project / 'results.csv').write_text('scene,psnr\nnight,30.5\n')
    result = self.qa('upload', '--each-row', 'results.csv', '--input-from', 'scene', cwd=self.project, server=server, ci=False)
    self.assertEqual(result.returncode, 0, result.stderr)
    folder = Path(server.outputs()[-1]['output_directory'])
    self.assertEqual(json.loads((folder / 'metrics.json').read_text())['psnr'], 30.5)
    self.assertEqual(json.loads((folder / 'run.json').read_text())['input_path'], 'night')

  def test_names_with_dots_are_different_runs(self):
    server = self.server()
    for name in ('TEST-com.kitefin.CodecTest.xml', 'TEST-com.kitefin.PlannerTest.xml'):
      (self.work / name).write_text(REPORT)
    result = self.qa('upload', '--each', 'TEST-com.kitefin.CodecTest.xml', 'TEST-com.kitefin.PlannerTest.xml', server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    finished = [body for body in server.outputs() if not body['is_pending']]
    self.assertEqual([body['input_path'] for body in finished], ['unit-tests/TEST-com.kitefin.CodecTest', 'unit-tests/TEST-com.kitefin.PlannerTest'])
    sent = [path for path, *_ in server.puts()]
    for name in ('TEST-com.kitefin.CodecTest.xml', 'TEST-com.kitefin.PlannerTest.xml'):
      self.assertEqual(len([path for path in sent if path.endswith(name)]), 1, sent)

  def test_outside_the_ci_the_run_is_named_after_its_file(self):
    server = self.server()
    result = self.qa('upload', 'junit.xml', '--project', 'kitefin/planner', server=server, ci=False)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual((server.outputs()[-1]['input_path'], server.outputs()[-1]['batch_label']), ('junit', '@alice| default'))

  def test_a_dry_run_sends_nothing(self):
    server = self.server()
    result = self.qa('--dryrun', 'upload', 'junit.xml', '-m', 'coverage=0.8', server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn('unit-tests/junit: 1 files', result.stdout)
    self.assertIn('"tests": 3', result.stdout)
    self.assertIn('"coverage": 0.8', result.stdout)
    self.assertEqual((server.outputs(), server.puts()), ([], []))
    self.assertFalse((self.work / 'output').exists())

  def test_a_dry_run_needs_no_server(self):
    result = self.qa('--dryrun', '--label', 'nightly', 'upload', 'junit.xml')
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn('project: kitefin/planner', result.stdout)
    self.assertIn(f'commit: {COMMIT}', result.stdout)
    self.assertIn('batch: nightly', result.stdout)
    self.assertIn('QABOARD_URL', result.stdout)
    self.assertIn('unit-tests/junit: 1 files', result.stdout)
    # outside the CI, runs go to the user's own batch
    result = self.qa('--dryrun', 'upload', 'junit.xml', '--project', 'kitefin/planner', '--commit', COMMIT, ci=False)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn('batch: default (your own, "@alice| default"', result.stdout)

  def test_a_dry_run_says_what_the_upload_does(self):
    """--dryrun prints plan_run(), and the upload start_run() with the same arguments"""
    for ci, args in [(True, ('--label', 'nightly', '-c', 'O3', 'upload', '--batch', 'unit-tests', 'junit.xml')),
                     (False, ('upload', 'junit.xml', '--project', 'kitefin/planner', '--commit', COMMIT, '--input', 'codec'))]:
      with self.subTest(ci=ci):
        server = self.server()
        dryrun = self.qa('--dryrun', *args, server=server, ci=ci)
        self.assertEqual(dryrun.returncode, 0, dryrun.stderr)
        said = dict(line.split(': ', 1) for line in dryrun.stdout.splitlines() if ': ' in line and not line.startswith(' '))
        folder = next(line.split('folder: ', 1)[1] for line in dryrun.stdout.splitlines() if 'folder: ' in line)
        result = self.qa(*args, server=server, ci=ci)
        self.assertEqual(result.returncode, 0, result.stderr)
        started = server.outputs()[0]
        batch = f"{started['raw_batch_label']} (your own, \"{started['batch_label']}\": outside the CI)" if started['batch_label'] != started['raw_batch_label'] else started['batch_label']
        if started.get('batch'):
          batch += f", {started['batch']} on the runs' cards"
        self.assertEqual((said['project'], said['commit'], said['batch']), (started['project'], started['commit_sha'], batch))
        self.assertIn(f"{started['input_path']}: 1 files", dryrun.stdout)
        # outside a project: a copy until the server has it, not an output/ folder here
        self.assertTrue(Path(folder).is_relative_to(self.home / '.cache' / 'qaboard' / 'uploads'), folder)
        self.assertFalse(Path(folder).exists())
        self.assertFalse((self.work / 'output').exists())

  def test_errors_name_the_options(self):
    server = self.server()
    for args, expected in [
      (('--input', '../up'), "--input ../up: name the run"),
      (('--commit', 'nope'), "--commit nope: give the commit's full id"),
    ]:
      with self.subTest(args=args):
        result = self.qa('upload', 'junit.xml', '--project', 'kitefin/planner', *args, server=server, ci=False, QA_STORAGE='upload')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(expected, result.stderr)
        self.assertNotIn('start_run(', result.stderr)

  def test_a_folder_is_sent_without_hidden_folders_and_earlier_runs(self):
    server = self.server()
    (self.work / '.git').mkdir()
    (self.work / '.git' / 'config').write_text('secret')
    # what older versions of qa left here, or `qa run`'s runs
    (self.work / 'output' / 'default' / 'junit').mkdir(parents=True)
    (self.work / 'output' / 'default' / 'junit' / 'junit.xml').write_text(REPORT)
    result = self.qa('upload', '.', '--input', 'all', server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    sent = sorted(name for name in server.files if '/' in name)
    self.assertEqual(sent, ['work/junit.xml'])
    self.assertEqual(server.outputs()[-1]['metrics']['tests'], 3)

  def test_a_log_of_yours_is_kept(self):
    server = self.server()
    (self.work / 'log.txt').write_text('the build log\n')
    result = self.qa('upload', 'junit.xml', 'log.txt', server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(server.files['log.txt'], b'the build log\n')

  def test_a_report_under_another_name_gets_a_hint(self):
    server = self.server()
    (self.work / 'results.xml').write_text(REPORT)
    (self.work / 'pom.xml').write_text('<project/>')
    result = self.qa('upload', 'results.xml', 'pom.xml', server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn('results.xml looks like a test report', result.stderr)
    self.assertIn('--as junit.xml', result.stderr)
    self.assertNotIn('pom.xml looks like', result.stderr)

  def test_several_reports_add_up_and_benchmarks_are_metrics(self):
    server = self.server()
    # another class's tests (Maven writes a file per class): they add up
    (self.work / 'TEST-b.xml').write_text(REPORT.replace('tests.codec', 'tests.maps'))
    benchmarks = (ROOT / 'tests/fixtures/benchmarks/pytest-benchmark.json').read_bytes()
    (self.work / 'pytest.benchmarks.json').write_bytes(benchmarks)
    result = self.qa('upload', 'junit.xml', 'TEST-b.xml', 'pytest.benchmarks.json', server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    metrics = server.outputs()[-1]['metrics']
    self.assertEqual((metrics['tests'], metrics['failed']), (6, 2))
    from qaboard.benchmarks import benchmark_metrics
    expected = benchmark_metrics(ROOT / 'tests/fixtures/benchmarks/pytest-benchmark.json')
    self.assertTrue(expected)
    for key, value in expected.items():
      self.assertAlmostEqual(metrics[key], float(value))
    # with their definitions, grouped so that the web app charts them over commits
    definitions = server.outputs()[-1]['metrics_definitions']
    self.assertEqual((definitions['failed']['group'], definitions['failed']['aggregation'], definitions['failed']['part_of']), ('Tests', 'sum', 'tests'))
    self.assertEqual(definitions['tests_test_codec_py_test_encode_64']['group'], 'Benchmarks/codec')

  def test_a_benchmarkdotnet_file_per_class_keeps_its_names(self):
    from qaboard.upload_command import read_metrics
    file = ROOT / 'tests/fixtures/benchmarks/benchmarkdotnet.json'
    metrics = read_metrics({'A-report-full-compressed.json': file, 'gbench.benchmarks.json': ROOT / 'tests/fixtures/benchmarks/google-benchmark.json'})
    self.assertEqual(metrics['kitefin_telemetry_codecbenchmarks_checksum_size_64'].definition['group'], 'Benchmarks/Kitefin.Telemetry.CodecBenchmarks')
    self.assertIn('gbench_bm_checksum', metrics)

  def test_several_benchmark_files_are_told_apart(self):
    from qaboard.upload_command import read_metrics
    fixtures = ROOT / 'tests/fixtures/benchmarks'
    metrics = read_metrics({'pytest.benchmarks.json': fixtures / 'pytest-benchmark.json', 'gbench.benchmarks.json': fixtures / 'google-benchmark.json'})
    self.assertEqual(metrics['pytest_tests_test_codec_py_test_encode_64'].definition['group'], 'Benchmarks/pytest/codec')
    self.assertEqual(metrics['gbench_bm_checksum'].definition['group'], 'Benchmarks/gbench')

  def test_a_file_that_isnt_what_its_name_says_is_still_saved(self):
    server = self.server()
    (self.work / 'junit.xml').write_text('<html>not a report</html>')
    result = self.qa('upload', 'junit.xml', server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn('No metrics read from junit.xml', result.stderr)
    self.assertIn('junit.xml', server.files)

  def test_failed(self):
    server = self.server()
    result = self.qa('upload', 'junit.xml', '--failed', server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertTrue(server.outputs()[-1]['is_failed'])

  def test_what_it_refuses(self):
    server = self.server()
    (self.work / 'other').mkdir()
    (self.work / 'other' / 'junit.xml').write_text(REPORT)
    (self.work / 'empty').mkdir()
    (self.work / 'metrics.json').write_text('{"a": 1}')
    for args, message, ci in [
      (('upload', 'missing.xml'), 'missing.xml: no such file or folder', True),
      (('upload', 'missing-*.xml'), 'no such file or folder', True),
      (('upload', 'empty'), 'Nothing to upload', True),
      (('upload', 'junit.xml', 'other/junit.xml'), 'would both be saved as junit.xml', True),
      (('upload', 'junit.xml', 'other', '--as', 'x.xml'), '--as names one file or folder', True),
      (('upload', '--each', '--input', 'a', 'junit.xml'), "can't be used with --input", True),
      (('upload', 'junit.xml', '-m', 'accuracy'), 'give metrics as name=value', True),
      (('upload', 'junit.xml', 'other', '--project', 'kitefin/planner'), 'Name the run with --input', False),
      (('upload', 'junit.xml'), "Which project? Give --project group/repo", False),
      (('--offline', 'upload', 'junit.xml'), "can't be --offline", True),
      (('upload', 'metrics.json'), 'every run has a metrics.json that QA-Board writes', True),
      (('upload', 'junit.xml', '--as', '../x.xml'), "give a name in the run's folder", True),
      (('upload', '--each', 'junit.xml', 'other/junit.xml'), 'would be the same run', True),
    ]:
      with self.subTest(args=args):
        result = self.qa(*args, server=server, ci=ci)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(message, result.stderr)
    self.assertEqual((server.outputs(), server.puts()), ([], []))
    result = self.qa('upload', 'junit.xml')
    self.assertNotEqual(result.returncode, 0)
    # a CI job can't sign in with a browser
    self.assertIn('Which QA-Board server?', result.stderr)
    self.assertIn('Set QABOARD_URL', result.stderr)
    self.assertNotIn('qa auth login', result.stderr)

  def test_without_a_server_it_says_how_to_sign_in(self):
    args = ('upload', 'junit.xml', '--project', 'kitefin/planner', '--commit', COMMIT)
    result = self.qa(*args, ci=False)
    self.assertEqual(result.returncode, 1, result.stderr)
    self.assertIn("error: Which QA-Board server? You aren't signed in to one yet.", result.stderr)
    self.assertIn('qa auth login --server https://', result.stderr)
    # signing in is enough: variables are for CI
    self.assertNotIn('QABOARD_URL', result.stderr)
    # what people and agents try first says the same
    dryrun = self.qa('--dryrun', *args, ci=False)
    self.assertEqual(dryrun.returncode, 0, dryrun.stderr)
    self.assertIn('qa auth login --server https://', dryrun.stdout)
    self.assertNotIn('QABOARD_URL', dryrun.stdout)

  def test_signed_in_to_several_servers_it_asks_which(self):
    hosts = self.home / 'qaboard' / 'hosts.yaml'
    hosts.parent.mkdir(parents=True, exist_ok=True)
    hosts.write_text(json.dumps({f"https://{name}.example": {'user': 'alice', 'token': 'qab_pat_x'} for name in ('one', 'two')}))
    result = self.qa('upload', 'junit.xml', '--project', 'kitefin/planner', ci=False)
    self.assertEqual(result.returncode, 1, result.stderr)
    self.assertIn('You are signed in to several: https://one.example, https://two.example.', result.stderr)
    self.assertIn('export QABOARD_URL=https://one.example', result.stderr)

  def test_fails_when_the_server_doesnt_have_the_files(self):
    for options, message, missing in [
      ({'uploads': False}, "doesn't accept uploaded files", None),
      ({'file_errors': {'junit.xml': [(413, {'error': 'junit.xml is larger than what this server accepts', 'reason': 'too_large'})]}}, 'larger than what this server accepts', "all the files of the run"),
      ({'output_status': 403, 'output_error': {'error': 'You need the developer role', 'reason': 'missing_role'}}, 'You need the developer role', None),
    ]:
      with self.subTest(options=options):
        result = self.qa('upload', 'junit.xml', server=self.server(**options))
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(message, result.stderr)
        self.assertEqual(result.stderr.count(message), 1, result.stderr)  # said once
        if missing:
          self.assertIn(f"QA-Board doesn't have {missing} unit-tests/junit", result.stderr)
        else:
          # refused when it started: nothing was sent, nothing to send later
          self.assertIn("error: QA-Board refused the run", click.unstyle(result.stderr))
          self.assertNotIn('qa sync', result.stderr)

  def test_a_run_refused_for_want_of_a_token_says_to_sign_in_once(self):
    server = self.server(output_status=401, output_error={'error': "Sign in to do this: run `qa auth login`, or send a token with the ingest scope.", 'reason': 'login_required'})
    result = self.qa('upload', 'junit.xml', '--project', 'kitefin/planner', server=server, ci=False)
    self.assertEqual(result.returncode, 1, result.stderr)
    stderr = click.unstyle(result.stderr)
    self.assertIn(f"error: Not signed in to {server.url}: QA-Board needs a token to save files.", stderr)
    self.assertEqual(stderr.count('qa auth login'), 1, stderr)
    self.assertIn(f"hint: qa auth login --server {server.url}, then run this qa upload again", stderr)
    # nothing about logging on, sending it later, or where it would be
    for noise in ('refused the run', 'qa sync', 'Logging goes on', '/commit/', 'what QA-Board chose'):
      self.assertNotIn(noise, stderr)
    self.assertEqual(server.puts(), [])
    self.assertFalse((self.work / 'output').exists())
    self.assertEqual(list((self.home / '.cache' / 'qaboard' / 'uploads').rglob('*.xml')), [])

  def test_outside_git_it_says_so_once_and_leaves_nothing_behind(self):
    server = self.server()
    result = self.qa('upload', 'junit.xml', '--project', 'kitefin/planner', server=server, ci=False)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(server.outputs()[-1]['commit_sha'], '<local:alice>')
    self.assertIn("not in a git repository: the run has no commit. It joins your other runs from this machine (<local:alice>)", result.stderr)
    self.assertIn("--commit <sha> attaches it to a commit", result.stderr)
    self.assertNotIn('commit=', result.stderr)
    self.assertNotIn('default branch', result.stderr)
    # the address once, with the placeholder commit quoted; no branch to show trends of
    self.assertEqual(result.stderr.count('/commit/'), 1, result.stderr)
    self.assertIn('/kitefin/planner/commit/%3Clocal%3Aalice%3E?', result.stderr)
    self.assertNotIn('trends', result.stderr)
    self.assertNotIn('run files:', result.stderr)
    # the copy it sent from is gone, and nothing was written here
    self.assertFalse((self.work / 'output').exists())
    self.assertEqual([path for path in (self.home / '.cache' / 'qaboard' / 'uploads').rglob('*') if path.is_file()], [])

  def test_in_a_project_with_a_shared_storage(self):
    server = self.server()
    (self.project / 'junit.xml').write_text(REPORT)
    result = self.qa('--label', 'nightly', 'upload', 'junit.xml', cwd=self.project, server=server, ci=False)
    self.assertEqual(result.returncode, 0, result.stderr)
    finished = server.outputs()[-1]
    # like `qa --share`: outside the CI, in the user's own batch; the project is the qaboard.yaml's
    self.assertEqual((finished['project'], finished['commit_sha'], finished['batch_label']), ('kitefin/detector', self.commit, '@alice| nightly'))
    self.assertNotIn('storage', finished)
    self.assertEqual(server.files, {})
    run_dir = Path(finished['output_directory'])
    self.assertTrue(run_dir.is_relative_to(self.storage))
    self.assertEqual((run_dir / 'junit.xml').read_text(), REPORT)
    self.assertEqual(json.loads((run_dir / 'metrics.json').read_text())['tests'], 3)

  def test_where_the_shared_storage_isnt_mounted_the_files_are_sent(self):
    # e.g. a GitHub-hosted runner, for a project that keeps its shared storage
    missing = Path(self.tmp.name).resolve() / 'not-mounted'
    yaml = (self.project / 'qaboard.yaml').read_text().replace(f"storage: {self.storage}", f"storage: {missing}")
    (self.project / 'qaboard.yaml').write_text(yaml)
    server = self.server()
    (self.project / 'junit.xml').write_text(REPORT)
    result = self.qa('upload', 'junit.xml', cwd=self.project, server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn("the shared storage isn't here", result.stderr)
    started, finished = server.outputs()
    self.assertEqual((finished['project'], finished['storage']), ('kitefin/detector', 'upload'))
    self.assertNotIn('output_directory', finished)
    self.assertEqual(server.files['junit.xml'], REPORT.encode())
    self.assertFalse(any(missing.rglob('junit.xml')))


ENTRYPOINT = """
import os, time
def run(context):
  time.sleep(float(os.environ.get('RUN_SECONDS') or 0))
  (context.output_dir / "result.txt").write_text(context.input_path.read_text().upper())
  print("processed", context.input_path.name)
  return {"is_failed": False, "length": len(context.input_path.read_text())}
"""


# the run gets $STOP_WITH once it starts to send its results
STOPPED = """
import os, subprocess
def stop(output_dir):
  record = output_dir / '.qaboard/unsent.json'
  subprocess.Popen(['sh', '-c', f'until [ -e "{record}" ]; do sleep 0.05; done; sleep 0.3; kill -{os.environ["STOP_WITH"]} {os.getpid()}'],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
"""


class TestQaRunWithoutASharedStorage(QaTestCase):
  def setUp(self):
    super().setUp()
    (self.project / 'qaboard.yaml').write_text(
      "project:\n  name: kitefin/detector\n  url: git@example.com:kitefin/detector.git\n  entrypoint: qa_main.py\n"
      f"inputs:\n  database:\n    linux: {self.project}\n    windows: {self.project}\n"
    )
    (self.project / 'qa_main.py').write_text(ENTRYPOINT)
    (self.project / 'inputs').mkdir()
    (self.project / 'inputs' / 'a.txt').write_text('hello')
    git(self.project, 'add', '.')
    git(self.project, 'commit', '-q', '-m', 'An entrypoint')
    self.commit = git(self.project, 'rev-parse', 'HEAD')

  def qa_in_project(self, *args, server=None, **env):
    return self.qa(*args, cwd=self.project, server=server, ci=False, **env)

  def test_a_shared_run_sends_its_files(self):
    server = self.server()
    result = self.qa_in_project('--share', 'run', '-i', 'inputs/a.txt', server=server)
    self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
    started, finished = server.outputs()
    for body in (started, finished):
      self.assertEqual(body['storage'], 'upload')
      self.assertNotIn('output_directory', body)
    self.assertEqual((finished['is_pending'], finished['metrics']['length']), (False, 5))
    self.assertEqual(server.files['result.txt'], b'HELLO')
    self.assertIn(b'processed a.txt', server.files['log.txt'])
    for name in ('run.json', 'metrics.json', 'manifest.outputs.json'):
      self.assertIn(name, server.files)
    # saved in the project's output/ folder, like a run that isn't shared, and sent before the run shows as finished
    self.assertTrue(list((self.project / 'output').rglob('result.txt')))
    kinds = [method for method, path, *_ in server.requests if method == 'PUT' or path.rstrip('/') == '/api/v1/output']
    self.assertEqual((kinds[0], kinds[-1], kinds[-2]), ('POST', 'POST', 'PUT'))
    self.assertIn('files to QA-Board', result.stderr)

  def record(self):
    records = list((self.project / 'output').rglob('.qaboard/unsent.json'))
    return json.loads(records[0].read_text()) if records else None

  def test_a_run_whose_files_didnt_all_arrive_is_sent_later(self):
    too_large = (413, {'error': 'result.txt is larger than what this server accepts.', 'reason': 'too_large'})
    server = self.server(file_errors={'result.txt': [too_large]})
    result = self.qa_in_project('run', '-i', 'inputs/a.txt', server=server)
    self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
    self.assertEqual(server.outputs()[-1]['data']['files_missing'], 1)
    self.assertIn('To send it later: qa sync ', result.stderr)
    self.assertEqual(self.record()['reason'], 'not all its files were sent')
    # e.g. once the admins raised the limit
    sent = self.qa_in_project('sync', server=server)
    self.assertEqual(sent.returncode, 0, sent.stderr + sent.stdout)
    self.assertEqual(server.files['result.txt'], b'HELLO')
    finished = server.outputs()[-1]
    # the server forgets what was missing
    self.assertEqual((finished['is_pending'], finished['metrics']['length'], finished['data']['files_missing']), (False, 5, None))
    self.assertIsNone(self.record())
    again = self.qa_in_project('sync', server=server)
    self.assertIn('Nothing to send: no run waits to be sent under ', again.stderr)

  def test_a_run_whose_start_was_missed_replaces_the_files_of_the_attempt_before(self):
    for args, kept in (((), False), (('--keep-previous',), True)):
      with self.subTest(args=args):
        # the server doesn't take the run when it starts, only once it ended
        server = self.server(rate_limits=[{'retry_after': 3600, 'error': 'busy'}])
        server.files['old.txt'] = b'from an earlier attempt'
        result = self.qa_in_project('run', *args, '-i', 'inputs/a.txt', server=server)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertEqual(server.files['result.txt'], b'HELLO')
        self.assertEqual('old.txt' in server.files, kept)

  def test_a_run_while_the_server_is_away_is_sent_later(self):
    result = self.qa_in_project('run', '-i', 'inputs/a.txt', QABOARD_URL='http://127.0.0.1:9')
    self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
    self.assertIn('To send it later: qa sync ', result.stderr)
    server = self.server()
    sent = self.qa_in_project('sync', '--server', server.url, QABOARD_URL='http://127.0.0.1:9')
    self.assertEqual(sent.returncode, 0, sent.stderr + sent.stdout)
    self.assertEqual((server.files['result.txt'], server.outputs()[-1]['metrics']['length']), (b'HELLO', 5))

  def test_a_run_that_reached_the_server_leaves_nothing_to_send(self):
    self.assertEqual(self.qa_in_project('run', '-i', 'inputs/a.txt', server=self.server()).returncode, 0)
    self.assertIsNone(self.record())

  @unittest.skipIf(os.name == 'nt', "signals")
  def test_stopped_while_it_sends_its_files(self):
    """Killed, the run can still be sent; interrupted, it isn't a failed run: only its sending was stopped"""
    busy = (503, {'error': 'busy'})
    code = "import signal, qaboard\n" + STOPPED + "\nwith qaboard.start_run(input='a', share=True) as run:\n  (run.output_dir / 'result.txt').write_text('HELLO')\n  stop(run.output_dir)\n"
    (self.project / 'qa_main.py').write_text(STOPPED + ENTRYPOINT.replace("  print(", "  stop(context.output_dir)\n  print("))
    git(self.project, 'commit', '-q', '-am', 'Stopped')
    for how, signal in (('run', 'KILL'), ('run', 'INT'), ('run', 'TERM'), ('start_run', 'KILL'), ('start_run', 'TERM')):
      with self.subTest(how=how, signal=signal):
        server = self.server(file_errors={'result.txt': [busy] * 5})
        env = {'STOP_WITH': signal, 'QABOARD_URL': server.url}
        if how == 'run':
          result = self.qa_in_project('run', '-i', 'inputs/a.txt', server=server, **env)
        else:
          result = self.python(code=code, server=server, **env)
        self.assertNotEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('result.txt', server.files)
        if how == 'run' and signal != 'KILL':
          # the server knows how it ended, without that file
          self.assertIn("Interrupted while qa was sending the run's results", result.stderr)
          finished = server.outputs()[-1]
          self.assertEqual((finished['is_pending'], finished['metrics']['is_failed'], finished['data']['files_missing']), (False, False, 1))
        self.assertFalse(self.record()['payload'].get('is_failed'))
        server.file_errors.clear()
        sent = self.qa_in_project('sync', server=server)
        self.assertEqual(sent.returncode, 0, sent.stderr + sent.stdout)
        self.assertEqual(server.files['result.txt'], b'HELLO')
        self.assertFalse(server.outputs()[-1]['is_pending'])
        self.assertIsNone(self.record())

  def test_a_run_still_being_sent_is_left_alone(self):
    import signal
    self.assertEqual(self.qa_in_project('run', '-i', 'inputs/a.txt', QABOARD_URL='http://127.0.0.1:9').returncode, 0)
    path, = (self.project / 'output').rglob('.qaboard/unsent.json')
    server = self.server()
    process = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
    try:
      record = {**json.loads(path.read_text()), 'sending': {'host': socket.gethostname(), 'pid': process.pid}}
      path.write_text(json.dumps(record))
      if os.name != 'nt':
        result = self.qa_in_project('sync', '--server', server.url)
        self.assertEqual((result.returncode, server.requests), (0, []), result.stderr)
        self.assertIn('is still sending it', result.stdout)
    finally:
      process.send_signal(signal.SIGTERM)
      process.wait()
    self.assertIn('sent: ', self.qa_in_project('sync', '--server', server.url).stdout)

  def test_a_run_says_it_still_runs(self):
    server = self.server()
    result = self.qa_in_project('--share', 'run', '-i', 'inputs/a.txt', server=server, RUN_SECONDS='1.5', QA_HEARTBEAT_INTERVAL='0.3')
    self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
    started, finished = server.outputs()
    self.assertTrue(started['heartbeat'])
    self.assertNotIn('heartbeat', finished)
    self.assertGreaterEqual(len(server.progress()), 2)
    # no metrics: only what the run uses of its machine so far (qaboard/system_metrics.py)
    self.assertTrue(all(set(body) == {'resources'} for body in server.progress()))
    self.assertEqual(finished['data']['resources']['version'], 1)

  def test_runs_are_shared_by_default(self):
    server = self.server()
    result = self.qa_in_project('run', '-i', 'inputs/a.txt', server=server)
    self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
    self.assertEqual({body['batch_label'] for body in server.outputs()}, {'@alice| default'})
    self.assertEqual(len(server.puts('result.txt')), 1)

  def test_a_local_run_sends_nothing(self):
    server = self.server()
    result = self.qa_in_project('--offline', 'run', '-i', 'inputs/a.txt', server=server)
    self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
    self.assertEqual((server.outputs(), server.puts()), ([], []))
    # --share is the default: scripts that still give it work
    result = self.qa_in_project('--share', '--offline', 'run', '-i', 'inputs/a.txt', server=server)
    self.assertEqual(result.returncode, 0, result.stderr + result.stdout)

  def test_without_a_server_runs_stay_here_and_it_says_so(self):
    result = self.qa_in_project('run', '-i', 'inputs/a.txt')
    self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
    self.assertIn('warning: Results stay in output/, not shown in QA-Board (no QA-Board server is set', result.stderr)
    self.assertNotIn('not sure where', result.stderr)
    self.assertNotIn('stay in output/', self.qa_in_project('--offline', 'run', '-i', 'inputs/a.txt').stderr)

  def test_a_local_batch_runs_locally(self):
    # the runs `qa batch` starts decide as it did, not by themselves
    server = self.server()
    (self.project / 'batches.yaml').write_text("texts:\n  inputs:\n    - inputs/a.txt\n")
    result = self.qa_in_project('--offline', 'batch', '--batches-file', 'batches.yaml', 'texts', '--runner=local', server=server)
    self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
    self.assertEqual((server.outputs(), server.puts()), ([], []))
    self.assertTrue((self.project / 'output').is_dir())
    # a batch that can't share, without a server: its runs stay here too
    result = self.qa_in_project('batch', '--batches-file', 'batches.yaml', 'texts', '--runner=local')
    self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
    self.assertEqual(result.stderr.count('Results stay in output/'), 1, result.stderr)

  def test_a_batch_sends_each_run(self):
    server = self.server()
    (self.project / 'inputs' / 'b.txt').write_text('hi')
    (self.project / 'batches.yaml').write_text("texts:\n  inputs:\n    - inputs/a.txt\n    - inputs/b.txt\n")
    result = self.qa_in_project('--share', 'batch', '--batches-file', 'batches.yaml', 'texts', '--runner=local', server=server)
    self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
    finished = [body for body in server.outputs() if not body.get('is_pending')]
    self.assertEqual(sorted(body['metrics']['length'] for body in finished), [2, 5])
    self.assertEqual(len([1 for path, _, content in server.puts('result.txt')]), 2)

  def test_a_nearly_full_quota_is_said_once_per_command(self):
    said = f"warning: {NEARLY_FULL['message']}"
    server = self.server(storage_quota=NEARLY_FULL, batch_info=True)
    result = self.qa_in_project('--share', 'run', '-i', 'inputs/a.txt', server=server, NO_COLOR='1')
    self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
    self.assertEqual((result.stderr.count(said), result.stdout.count(said)), (1, 0), result.stderr)
    # no request more
    self.assertFalse([url for method, url, _, _ in server.requests if method == 'GET' and '/output/' in url])
    # once for a batch, not once per run: it asks when they ended
    server = self.server(storage_quota=NEARLY_FULL, batch_info=True)
    (self.project / 'inputs' / 'b.txt').write_text('hi')
    (self.project / 'batches.yaml').write_text("texts:\n  inputs:\n    - inputs/a.txt\n    - inputs/b.txt\n")
    batch = ('--share', 'batch', '--batches-file', 'batches.yaml', 'texts', '--runner=local')
    result = self.qa_in_project(*batch, server=server, NO_COLOR='1')
    self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
    self.assertEqual((result.stderr.count(said), result.stdout.count(said)), (1, 0), result.stderr)
    self.assertEqual([url for method, url, _, _ in server.requests if method == 'GET' and '/output/' in url], ['/api/v1/output/42?storage_quota=1'])
    result = self.qa_in_project(*batch, '--json', server=self.server(storage_quota=NEARLY_FULL, batch_info=True), NO_COLOR='1')
    self.assertEqual(json.loads(result.stdout)['storage_quota'], NEARLY_FULL)
    self.assertEqual(result.stderr.count(said), 1, result.stderr)

  def test_servers_that_say_nothing_of_quotas_change_nothing(self):
    # an older server, or no quota nearly full; one that fails to say
    (self.project / 'batches.yaml').write_text("texts:\n  inputs:\n    - inputs/a.txt\n")
    for server in (self.server(batch_info=True), self.server()):
      result = self.qa_in_project('--share', 'batch', '--batches-file', 'batches.yaml', 'texts', '--runner=local', '--json', server=server)
      self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
      self.assertIsNone(json.loads(result.stdout)['storage_quota'])
      self.assertNotIn('quota', result.stderr)

  def test_files_that_cant_be_sent_fail_the_ci_job(self):
    too_large = (413, {'error': 'result.txt is larger than what this server accepts', 'reason': 'too_large'})
    server = self.server(file_errors={'result.txt': [too_large]})
    result = self.qa_in_project('run', '-i', 'inputs/a.txt', server=server, CI='true', GITHUB_SHA=self.commit)
    self.assertEqual(result.returncode, 1, result.stderr + result.stdout)
    self.assertIn("QA-Board doesn't have all the files of the run", result.stderr)
    self.assertIn('larger than what this server accepts', result.stderr)
    self.assertEqual(server.outputs()[-1]['data']['files_missing'], 1)

  def test_the_servers_log_has_how_the_run_ended(self):
    server = self.server()
    (self.project / 'qa_main.py').write_text("def run(context):\n  print('working')\n  return {'is_failed': True, 'length': 1}\n")
    result = self.qa_in_project('--share', 'run', '-i', 'inputs/a.txt', server=server)
    self.assertEqual(result.returncode, 1)
    self.assertIn(b'The run has failed', server.files['log.txt'])
    self.assertIn(b'"length": 1', server.files['log.txt'])

  def test_a_run_that_exits_still_sends_what_it_did(self):
    server = self.server()
    (self.project / 'qa_main.py').write_text("import sys\ndef run(context):\n  (context.output_dir / 'partial.txt').write_text('x')\n  print('about to exit')\n  sys.exit(3)\n")
    result = self.qa_in_project('--share', 'run', '-i', 'inputs/a.txt', server=server)
    self.assertEqual(result.returncode, 1, result.stderr + result.stdout)
    self.assertIn('exited with 3', result.stdout + result.stderr)
    self.assertTrue(server.outputs()[-1]['metrics']['is_failed'])
    self.assertFalse(server.outputs()[-1]['is_pending'])
    self.assertEqual(server.files['partial.txt'], b'x')
    self.assertIn(b'about to exit', server.files['log.txt'])

  def test_in_the_ci_a_server_that_doesnt_accept_files_fails_the_job(self):
    server = self.server(uploads=False)
    result = self.qa_in_project('run', '-i', 'inputs/a.txt', server=server, CI='true', GITHUB_SHA=self.commit)
    self.assertEqual(result.returncode, 1, result.stderr + result.stdout)
    self.assertEqual(result.stderr.count("doesn't accept uploaded files"), 1, result.stderr)
    stderr = click.unstyle(result.stderr)
    self.assertIn('error: QA-Board refused the results (uploads_disabled)', stderr)
    # what to do is said once, at the end
    self.assertEqual(stderr.count('hint: Set `storage` in qaboard.yaml'), 1, stderr)
    self.assertNotIn('qaboard_config', result.stderr)   # not the request we sent
    self.assertNotIn('processed a.txt', result.stdout)  # in CI, results the server refuses aren't computed

  def test_a_server_without_a_shared_storage_refuses_runs_saved_in_a_folder(self):
    """storage.shared_folders off: runs that name a folder are refused (no_shared_storage), with what to do"""
    server = self.server(shared_folders=False)
    result = self.qa_in_project('run', '-i', 'inputs/a.txt', server=server, QA_STORAGE=str(self.storage))
    stderr = click.unstyle(result.stderr)
    self.assertEqual(stderr.count('warning: QA-Board refused the results: This QA-Board server has no storage shared with runs'), 1, stderr)
    self.assertIn('hint: Unset QA_STORAGE, or set QA_STORAGE=upload', stderr)
    self.assertNotIn('QABOARD_UPLOAD_ROOT', stderr)  # the fix of servers that don't take files
    self.assertNotIn('Failed to update QA-Board', stderr)
    # in CI, the job fails before computing results that would be lost
    result = self.qa_in_project('run', '-i', 'inputs/a.txt', server=server, CI='true', GITHUB_SHA=self.commit, QA_STORAGE=str(self.storage))
    self.assertEqual(result.returncode, 1, result.stderr + result.stdout)
    stderr = click.unstyle(result.stderr)
    self.assertIn('error: QA-Board refused the results (no_shared_storage): they were not saved.', stderr)
    self.assertEqual(stderr.count('hint: Unset QA_STORAGE, or set QA_STORAGE=upload'), 1, stderr)
    self.assertNotIn('processed a.txt', result.stdout)
    # sent, the files are taken
    result = self.qa_in_project('run', '-i', 'inputs/a.txt', server=server, CI='true', GITHUB_SHA=self.commit, QA_STORAGE='upload')
    self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
    self.assertIn('log.txt', server.files)

  def test_nothing_needs_a_shared_storage(self):
    # save-artifacts sends the commit, then its artifacts (qaboard/commit_artifacts.py)
    from .test_commit_artifacts import FakeServer as ArtifactsServer
    server = ArtifactsServer(subproject='', project='kitefin/detector')
    self.addCleanup(server.close)
    result = self.qa_in_project('save-artifacts', server=server)
    self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
    self.assertEqual(server.commits[0]['git_commit_sha'], self.commit)
    self.assertEqual(server.files['qaboard.yaml'], (self.project / 'qaboard.yaml').read_bytes())
    self.assertIn('qaboard.yaml', json.loads(server.files['manifests/__qaboard.yaml.json']))
    self.assertIn('Sent 1 file (', result.stdout)
    self.assertIn(f'/kitefin/detector/commit/{self.commit}', result.stdout)
    # check-bit-accuracy compares the reference's manifests, optimize reads metrics from the API
    (self.project / 'batches.yaml').write_text("texts:\n  inputs: [missing.txt]\n")
    result = self.qa_in_project('check-bit-accuracy', '--batches-file', 'batches.yaml', '--batch', 'texts')
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertNotIn('storage shared', result.stderr)
    self.assertIn('There are no runs to compare', result.stderr)


class TestTrendsUrl(unittest.TestCase):
  """qa upload prints where the branch's test reports and benchmarks show over its commits"""
  def run_like(self, **kwargs):
    from types import SimpleNamespace
    fields = dict(server='https://qa.example', project='group/sdk', sent=True, _setup=SimpleNamespace(commit_data={'commit_branch': 'feature/x'}))
    return SimpleNamespace(**{**fields, **kwargs})

  def test_for_grouped_metrics(self):
    from qaboard.metrics import Metric
    from qaboard.upload_command import trends_url
    grouped = {'tests': Metric(3, group='Tests')}
    self.assertEqual(trends_url(self.run_like(), grouped), 'https://qa.example/group/sdk/trends/feature/x')
    # nothing to see there: other metrics, a run the server doesn't have, no branch
    self.assertIsNone(trends_url(self.run_like(), {'psnr': Metric(30)}))
    self.assertIsNone(trends_url(self.run_like(sent=False), grouped))
    from types import SimpleNamespace
    self.assertIsNone(trends_url(self.run_like(_setup=SimpleNamespace(commit_data={})), grouped))
