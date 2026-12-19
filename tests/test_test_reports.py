"""
Tests for qaboard/test_reports.py: test reports of other formats than JUnit XML (go test -json, TRX, CTRF, TAP), read
into the tests of qaboard/junit.py. The web app reads the same files (webapp/src/viewers/junit/formats.js, tested by
webapp/src/viewers/__tests__/testReports.test.js on the same fixtures, tests/fixtures/test-reports/).
"""
import json
import tempfile
import unittest
from pathlib import Path

from qaboard.junit import junit_metrics, merge_reports, read_junit
from qaboard.test_reports import detect_format, is_test_report, parse_ctrf, parse_go, parse_tap, parse_test_report, parse_trx, read_test_report

from .test_benchmarks import imported_modules

FIXTURES = Path(__file__).parent / 'fixtures' / 'test-reports'


class TestFixtures(unittest.TestCase):
  def test_each_format_like_the_web_app(self):
    expected_files = sorted(FIXTURES.glob('*.expected.json'))
    self.assertEqual(len(expected_files), 4)
    for expected_file in expected_files:
      expected = json.loads(expected_file.read_text())
      with self.subTest(expected['report']):
        path = FIXTURES / expected['report']
        self.assertTrue(is_test_report(path.name))
        self.assertEqual(detect_format(path.read_bytes()), expected['format'])
        tests = read_test_report(path)
        self.assertEqual([{'id': t['id'], 'status': t['status'], 'time': round(t['time'], 6)} for t in tests], expected['tests'])
        metrics = {key: float(metric) for key, metric in junit_metrics(path).items() if key != 'test_time'}
        self.assertEqual(metrics, {key: float(value) for key, value in expected['metrics'].items()})

  def test_reports_of_several_formats_add_up(self):
    paths = [FIXTURES / 'go-test.json', FIXTURES / 'dotnet.trx', Path(__file__).parent / 'fixtures' / 'junit' / 'junit.xml']
    self.assertEqual(float(junit_metrics(paths)['tests']), 8 + 6 + 7)


class TestFormats(unittest.TestCase):
  def test_go_package_that_panicked(self):
    events = [
      {"Action": "start", "Package": "m/p"},
      {"Action": "run", "Package": "m/p", "Test": "TestA"},
      {"Action": "pass", "Package": "m/p", "Test": "TestA", "Elapsed": 0.5},
      {"Action": "run", "Package": "m/p", "Test": "TestB"},
      {"Action": "output", "Package": "m/p", "Test": "TestB", "Output": "panic: boom\n"},
      {"Action": "fail", "Package": "m/p", "Elapsed": 0.6},
      {"Action": "start", "Package": "m/q"},
      {"Action": "run", "Package": "m/q", "Test": "BenchmarkX"},
      {"Action": "pass", "Package": "m/q", "Test": "BenchmarkX"},
      {"Action": "fail", "Package": "m/q", "Elapsed": 0.1},
    ]
    tests = parse_go('\n'.join(json.dumps(e) for e in events) + '\nnot json\n')
    self.assertEqual([(t['id'], t['status'], t['time']) for t in tests],
                     [('m/p::TestA', 'passed', 0.5), ('m/p::TestB', 'failed', 0.0), ('m/q::(package failed)', 'error', 0.0)])

  def test_go_package_that_fails_then_passes_is_flaky(self):
    events = [{"Action": "start", "Package": "m/p"}, {"Action": "fail", "Package": "m/p"},
              {"Action": "start", "Package": "m/p"}, {"Action": "pass", "Package": "m/p"}]
    self.assertEqual([(t['id'], t['status']) for t in parse_go('\n'.join(json.dumps(e) for e in events))], [('m/p::(package failed)', 'flaky')])

  def test_trx_without_definitions_and_durations(self):
    trx = '<TestRun xmlns="http://microsoft.com/schemas/VisualStudio/TeamTest/2010"><Results>' \
          '<UnitTestResult testId="1" testName="A" outcome="Error" duration="1.00:00:02.5"/>' \
          '<UnitTestResult testId="2" testName="A" outcome="Inconclusive"/></Results></TestRun>'
    self.assertEqual([(t['id'], t['status'], t['time']) for t in parse_trx(trx)], [('A', 'error', 86402.5), ('A #2', 'skipped', 0.0)])
    with self.assertRaises(ValueError):
      parse_trx('<testsuites/>')

  def test_ctrf_of_older_reporters(self):
    # before CTRF 0.3, reporters wrote the suites in a string, without reportFormat
    data = {"results": {"tool": {"name": "jest"}, "tests": [
      {"name": "adds", "status": "passed", "duration": 12, "suite": "math.test.js > math"},
      {"name": "retried", "status": "passed", "duration": 5, "retryAttempts": [{"attempt": 1, "status": "failed"}]},
      {"name": "todo", "status": "pending", "duration": 0}]}}
    self.assertEqual(detect_format(json.dumps(data)), 'ctrf')
    self.assertEqual([(t['id'], t['status'], t['time']) for t in parse_ctrf(data)],
                     [('math.test.js > math::adds', 'passed', 0.012), ('retried', 'flaky', 0.005), ('todo', 'skipped', 0.0)])
    with self.assertRaises(ValueError):
      parse_ctrf({"results": []})

  def test_tap(self):
    tap = '\n'.join([
      'TAP version 14', '1..5',
      'ok 1 - adds',
      'not ok 2 - divides # TODO not yet',
      'ok 3 # skip no GPU',
      '# Subtest: parser',
      '    ok 1 - reads',
      '    1..1',
      'not ok 4 - parser',  # failed without a failed subtest: a hook failed
      'not ok 5 - writes',
      '  ---',
      '  message: "expected 2"',
      '  ...',
      'Bail out! the database is gone',
    ])
    self.assertEqual(detect_format(tap), 'tap')
    self.assertEqual([(t['id'], t['status']) for t in parse_tap(tap)], [
      ('adds', 'passed'), ('divides', 'skipped'), ('#3', 'skipped'), ('parser::reads', 'passed'), ('parser', 'failed'),
      ('writes', 'failed'), ('Bail out!', 'error'),
    ])

  def test_files_that_are_not_reports(self):
    for content in ('', 'hello', '{"a": 1}', '[1, 2]', '<html><body/></html>'):
      with self.subTest(content), self.assertRaises(ValueError):
        parse_test_report(content, 'out.json')

  def test_junit_reads_as_before(self):
    path = Path(__file__).parent / 'fixtures' / 'junit' / 'junit.xml'
    self.assertEqual(read_test_report(path), read_junit(path))
    self.assertEqual(len(merge_reports([read_test_report(path)])), 7)


class TestNames(unittest.TestCase):
  def test_names_like_the_web_app(self):
    # the same names as webapp/src/viewers/__tests__/fileTypes.test.js
    names = json.loads((Path(__file__).parent / 'fixtures' / 'file-types.json').read_text())
    for name in names['test_report']['yes'] + names['junit']['yes']:
      self.assertTrue(is_test_report(name), name)
    for name in names['test_report']['no']:
      self.assertFalse(is_test_report(name), name)


class TestMcp(unittest.TestCase):
  def test_qa_mcp_compares_them_like_junit_reports(self):
    from qaboard.evidence_outputs import compare_reports, output_type, parse_test_report as parse_report
    for name in ('go-test.json', 'dotnet.trx', 'ctrf-report.json', 'node.tap', 'junit.xml'):
      self.assertEqual(output_type(name, []).kind, 'junit', name)
    tests = parse_report((FIXTURES / 'dotnet.trx').read_bytes(), 'dotnet.trx')
    table = compare_reports(tests, tests[:-1], None)  # type: ignore
    self.assertIn('Kitefin.Client.Tests.ClientTests::Connect_SendsHello', [row.cells[0] for row in table.rows])


class TestUpload(unittest.TestCase):
  def test_a_report_under_another_name_says_which_to_give(self):
    from qaboard.upload_command import unnamed_report
    with tempfile.TemporaryDirectory() as tmp:
      for fixture, name, suggested in (('go-test.json', 'results.json', 'go-test.json'), ('ctrf-report.json', 'report.json', 'ctrf-report.json'),
                                       ('go-test.json', 'go-test.json', None), ('ctrf-report.expected.json', 'expected.json', None)):
        path = Path(tmp) / name
        path.write_bytes((FIXTURES / fixture).read_bytes())
        self.assertEqual(unnamed_report(name, path), suggested, fixture)


class TestIsolation(unittest.TestCase):
  def test_imports_only_the_standard_library(self):
    import sys
    path = Path(__file__).resolve().parent.parent / 'qaboard' / 'test_reports.py'
    allowed = set(sys.stdlib_module_names) | {'.junit'}
    for name in imported_modules(path):
      self.assertTrue((name if name.startswith('.') else name.split('.')[0]) in allowed, f'test_reports.py imports {name}')


if __name__ == '__main__':
  unittest.main()
