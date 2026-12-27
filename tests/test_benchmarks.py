"""
Benchmark files as metrics (qaboard/benchmarks.py): the harnesses' formats, our normalized format, the metrics.
The fixtures' *.expected.benchmarks.json are also checked by the web app's parser (webapp/src/viewers/benchmarks/):
change one, change the other.
"""
import json
import math
import os
import re
import tempfile
import unittest
from pathlib import Path

from qaboard.metrics import clean_definition
from qaboard.benchmarks import (
  Benchmark, benchmark_metrics, metric_group, metric_keys, parse_benchmarks, read_benchmarks, short_name, write_benchmarks,
)

fixtures = Path(__file__).parent / 'fixtures' / 'benchmarks'


def expected_path(path: Path) -> Path:
  return fixtures / (re.sub(r'(\.benchmarks)?\.(json|jsonl|txt|xml|csv)$', '', path.name) + '.expected.benchmarks.json')


def harness_files():
  return [p for p in sorted(fixtures.iterdir()) if '.expected.' not in p.name]


class TestBenchmarks(unittest.TestCase):
  maxDiff = None

  def assertClose(self, actual, expected, where=''):
    """Equal, with numbers within a relative 1e-12: the web app computes them too"""
    if isinstance(expected, dict):
      self.assertIsInstance(actual, dict, where)
      self.assertEqual(sorted(actual), sorted(expected), where)
      for key in expected:
        self.assertClose(actual[key], expected[key], f'{where}.{key}')
    elif isinstance(expected, list):
      self.assertEqual(len(actual), len(expected), where)
      for i, (a, e) in enumerate(zip(actual, expected)):
        self.assertClose(a, e, f'{where}[{i}]')
    elif isinstance(expected, float) or (isinstance(expected, int) and not isinstance(expected, bool)):
      self.assertTrue(math.isclose(actual, expected, rel_tol=1e-12), f'{where}: {actual} != {expected}')
    else:
      self.assertEqual(actual, expected, where)

  def test_fixtures(self):
    files = harness_files()
    self.assertEqual(len(files), 16)
    for path in files:
      with self.subTest(path.name):
        expected = json.loads(expected_path(path).read_text())
        self.assertClose(read_benchmarks(path).to_dict(), expected)

  def test_detects_the_format(self):
    sources = {p.name: read_benchmarks(p).source for p in harness_files()}
    self.assertEqual(sources, {
      'benchmarkdotnet.json': 'benchmarkdotnet',
      'cargo-criterion.jsonl': 'criterion',
      'catch2.xml': 'catch2',
      'criterion': 'criterion',
      'go-bench.txt': 'go',
      'google-benchmark-repetitions.json': 'google-benchmark',
      'google-benchmark.json': 'google-benchmark',
      'hyperfine.json': 'hyperfine',
      'jmh.json': 'jmh',
      'k6-handle-summary.json': 'k6',
      'k6-machine-readable.json': 'k6',
      'k6-summary-export.json': 'k6',
      'locust_stats.csv': 'locust',
      'vegeta.json': 'vegeta',
      'kitefin.benchmarks.json': 'kitefin-bench 2.3',
      'pytest-benchmark.json': 'pytest-benchmark',
    })

  def test_normalized_files_read_back(self):
    for path in harness_files():
      with self.subTest(path.name):
        benchmarks = read_benchmarks(path)
        with tempfile.TemporaryDirectory() as tmp:
          written = write_benchmarks(Path(tmp) / 'x.benchmarks.json', benchmarks)
          self.assertClose(read_benchmarks(written).to_dict(), benchmarks.to_dict())

  def test_pytest_benchmark(self):
    benchmarks = read_benchmarks(fixtures / 'pytest-benchmark.json')
    encode = benchmarks[0]
    self.assertEqual((encode.name, encode.group, encode.params), ('tests/test_codec.py::test_encode[64]', 'codec', {'size': 64}))
    self.assertEqual((encode.statistic, encode.stats['rounds'], encode.stats['iterations']), ('mean', 52083, 10))
    # without a group, the module
    self.assertEqual(benchmarks[2].group, 'tests/test_frames.py')
    self.assertEqual(benchmarks.context, {
      'machine': 'ci-runner-07', 'cpu': 'AMD EPYC 7763 64-Core Processor', 'cpu_count': 8, 'os': 'Linux 6.8.0-45-generic',
      'arch': 'x86_64', 'date': '2026-11-02T09:15:02.418935+00:00', 'harness': 'pytest-benchmark 5.1.0',
    })

  def test_google_benchmark(self):
    benchmarks = read_benchmarks(fixtures / 'google-benchmark.json')
    # BigO and RMS are not benchmarks, and an error has no time
    self.assertEqual([b.name for b in benchmarks], ['BM_Encode/64', 'BM_Encode/4096', 'BM_RouteLookup/size:1024/threads:4', 'BM_Checksum'])
    self.assertAlmostEqual(benchmarks[0].value, 62.318012412339601e-9, delta=1e-20)
    self.assertAlmostEqual(benchmarks[3].value, 1.2034519910812378e-3, delta=1e-17)
    self.assertEqual(benchmarks[2].params, {'size': '1024', 'threads': '4'})
    self.assertEqual(benchmarks[0].throughput['unit'], 'B/s')
    self.assertEqual(benchmarks[2].throughput['unit'], 'items/s')

    repeated = read_benchmarks(fixtures / 'google-benchmark-repetitions.json')
    plan = repeated[0]
    # the mean, median and stddev aggregates, not the repetitions' rows
    self.assertAlmostEqual(plan.value, 169.886054216614e-6, delta=1e-15)
    self.assertAlmostEqual(plan.stats['stddev'], 1.8721385327416e-6, delta=1e-15)
    self.assertEqual((plan.stats['rounds'], plan.stats['iterations']), (3, 4127))
    # --benchmark_report_aggregates_only: no iterations' rows
    self.assertEqual((repeated[1].name, repeated[1].stats['rounds']), ('BM_PlanRoute/grid:1024', 3))
    self.assertNotIn('iterations', repeated[1].stats)

  def test_criterion(self):
    messages = read_benchmarks(fixtures / 'cargo-criterion.jsonl')
    self.assertEqual([b.name for b in messages], ['varint/encode/64', 'varint/decode/64', 'plan_route'])
    self.assertEqual(messages[0].throughput['unit'], 'B/s')
    self.assertAlmostEqual(messages[0].throughput['value'], 64 / 62.13077e-9)
    directory = read_benchmarks(fixtures / 'criterion')
    # new/, not base/ (the previous results)
    self.assertEqual([b.name for b in directory], ['fib/iterative/20', 'fib/recursive/20', 'plan_route'])
    self.assertAlmostEqual(directory[1].value, 24715.02236e-9)
    with tempfile.TemporaryDirectory() as tmp, self.assertRaisesRegex(ValueError, 'no Criterion results'):
      read_benchmarks(tmp)

  def test_jmh(self):
    benchmarks = read_benchmarks(fixtures / 'jmh.json')
    self.assertEqual(benchmarks[1].name, 'com.kitefin.telemetry.CodecBenchmark.encode[size=4096]')
    self.assertAlmostEqual(benchmarks[1].value, 3.4121053214218703e-6)
    # throughput mode: larger is better, in operations per second
    lookup = benchmarks[2]
    self.assertEqual((lookup.unit, lookup.smaller_is_better), ('ops/s', False))
    self.assertAlmostEqual(lookup.value, 41203812.20517381)
    # a benchmark in two modes
    two_modes = json.loads((fixtures / 'jmh.json').read_text())[:1] * 2
    two_modes[1] = {**two_modes[1], 'mode': 'sample'}
    self.assertEqual([b.name for b in parse_benchmarks(json.dumps(two_modes))], [
      'com.kitefin.telemetry.CodecBenchmark.encode[size=64] (avgt)', 'com.kitefin.telemetry.CodecBenchmark.encode[size=64] (sample)',
    ])

  def test_go(self):
    benchmarks = read_benchmarks(fixtures / 'go-bench.txt')
    encode = benchmarks[0]
    self.assertEqual((encode.name, encode.group), ('example.com/kitefin/telemetry/codec.BenchmarkEncode/size=64', 'example.com/kitefin/telemetry/codec'))
    # -count=3: the mean of the file's 3 lines, and their spread
    self.assertAlmostEqual(encode.value, (65.43 + 64.91 + 66.02) / 3 * 1e-9)
    self.assertEqual(encode.stats['rounds'], 3)
    self.assertEqual(benchmarks.context['cpu_count'], 8)

  def test_benchmarkdotnet(self):
    benchmarks = read_benchmarks(fixtures / 'benchmarkdotnet.json')
    checksum = benchmarks[0]
    self.assertEqual((checksum.name, checksum.group, checksum.params), ('Kitefin.Telemetry.CodecBenchmarks.Checksum(Size: 64)', 'Kitefin.Telemetry.CodecBenchmarks', {'Size': '64'}))
    self.assertEqual(short_name(checksum), 'Checksum(Size: 64)')
    self.assertAlmostEqual(checksum.value, 332.3557975292206e-9)
    self.assertEqual(checksum.stats['rounds'], 3)
    self.assertEqual({b.name.rsplit('.', 1)[1]: b.stats['bytes_per_op'] for b in benchmarks}['Encode(Size: 64)'], 88)
    self.assertEqual(benchmarks.context['harness'], 'BenchmarkDotNet 0.15.8 (.NET 10.0.16)')
    # one entry per job: names say which. One that threw has no statistics
    data = json.loads((fixtures / 'benchmarkdotnet.json').read_text())
    row = data['Benchmarks'][0]
    data['Benchmarks'] = [
      {**row, 'DisplayInfo': f'CodecBenchmarks.Checksum: {job}(Runtime={job}) [Size=64]'} for job in ('.NET 8.0', '.NET 10.0')
    ] + [{**row, 'FullName': 'Threw', 'Statistics': None}]
    self.assertEqual([b.name.split(')', 1)[1] for b in parse_benchmarks(json.dumps(data))], [' (.NET 8.0(Runtime=.NET 8.0))', ' (.NET 10.0(Runtime=.NET 10.0))'])

  def test_catch2(self):
    benchmarks = read_benchmarks(fixtures / 'catch2.xml')
    self.assertEqual([b.name for b in benchmarks], ['Fibonacci/fib 10', 'Fibonacci/fib 15', 'Checksum/sum/sum 64', 'Checksum/sum/sum 4096'])
    fib, checksum = benchmarks[0], benchmarks[2]
    self.assertEqual((fib.group, short_name(fib), short_name(checksum)), ('Fibonacci', 'fib 10', 'sum/sum 64'))
    self.assertAlmostEqual(checksum.value, 11.6318e-9)
    self.assertAlmostEqual(checksum.stats['stddev'], 2.89841e-9)
    self.assertEqual((checksum.stats['rounds'], checksum.stats['iterations']), (30, 5044))
    self.assertEqual(benchmarks.context, {'harness': 'Catch2 3.16.1'})
    # Catch2 v2's root and group. With --benchmark-no-analysis, the deviation of 0 isn't one
    v2 = parse_benchmarks('<?xml version="1.0"?>\n<Catch name="b"><Group name="b"><TestCase name="T"><BenchmarkResults name="x" samples="10" iterations="2">'
                          '<mean value="5" ci="0"/><standardDeviation value="0" ci="0"/></BenchmarkResults>'
                          '<BenchmarkResults name="threw" samples="10" iterations="2"><failed message="no"/></BenchmarkResults></TestCase></Group></Catch>')
    self.assertEqual([(b.name, b.stats) for b in v2], [('T/x', {'mean': 5e-9, 'rounds': 10, 'iterations': 2})])
    with self.assertRaisesRegex(ValueError, 'not a catch2 file'):
      parse_benchmarks('<Catch2TestRun><TestCase>')

  def test_load_tests(self):
    for name in ('k6-summary-export.json', 'k6-handle-summary.json', 'k6-machine-readable.json'):
      with self.subTest(name):
        k6 = {b.name: b for b in read_benchmarks(fixtures / name)}
        # the scenarios with thresholds, not k6's {expected_response:true}
        self.assertEqual(list(dict.fromkeys(b.group for b in k6.values())), ['all requests', 'browse', 'checkout'])
        self.assertTrue(0.04 < k6['browse/p50'].value < 0.05 and 0.05 < k6['browse/p95'].value < 0.06)
        # with a rate in the file, or from the test's duration
        self.assertTrue(19 < k6['checkout/throughput'].value < 21)
        self.assertEqual((k6['checkout/throughput'].unit, k6['checkout/throughput'].smaller_is_better), ('req/s', False))
        self.assertTrue(50 < k6['checkout/failed'].value < 55)
    # percentiles are those k6 was asked for (--summary-trend-stats)
    self.assertIn('browse/p99', [b.name for b in read_benchmarks(fixtures / 'k6-summary-export.json')])
    self.assertNotIn('browse/p99', [b.name for b in read_benchmarks(fixtures / 'k6-machine-readable.json')])

    vegeta = {b.name: b.value for b in read_benchmarks(fixtures / 'vegeta.json')}
    self.assertEqual(list(vegeta), [f'all requests/{x}' for x in ('p50', 'p90', 'p95', 'p99', 'throughput', 'failed')])
    self.assertAlmostEqual(vegeta['all requests/p99'], 0.093875741)
    self.assertAlmostEqual(vegeta['all requests/failed'], 2)

    locust = {b.name: b.value for b in read_benchmarks(fixtures / 'locust_stats.csv')}
    self.assertEqual((locust['GET /items/p95'], locust['GET /items/failed']), (0.076, 0))
    self.assertAlmostEqual(locust['all requests/failed'], 100 / 364)
    header = (fixtures / 'locust_stats.csv').read_text().splitlines()[0]
    quoted = parse_benchmarks(f'{header}\n' + 'GET,"/a?x=1,2",2,1,N/A,5,1,9,0,1.5,0,N/A' + ',7' * 10 + '\nGET,/never,0,0' + ',N/A' * 18)
    self.assertEqual([b.name for b in quoted], [f'GET /a?x=1,2/{x}' for x in ('p90', 'p95', 'p99', 'throughput', 'failed')])

    metrics = benchmark_metrics(fixtures / 'k6-summary-export.json')
    failed = metrics['checkout_failed'].definition
    self.assertEqual((failed['suffix'], failed['group'], failed['smaller_is_better']), (' %', 'Benchmarks/checkout', True))
    self.assertEqual(metrics['checkout_p99'].definition['suffix'], ' ms')

  def test_unique_names(self):
    text = json.dumps({'results': [{'command': 'sleep 0.1', 'mean': 0.1}, {'command': 'sleep 0.1', 'mean': 0.2}]})
    self.assertEqual([b.name for b in parse_benchmarks(text)], ['sleep 0.1', 'sleep 0.1 #2'])

  def test_errors(self):
    with tempfile.TemporaryDirectory() as tmp:
      for content, message in [('', 'unknown benchmark file'), ('{"a": 1}', 'unknown benchmark file'), ('not json', 'unknown')]:
        with self.subTest(content):
          path = Path(tmp) / 'bench.json'
          path.write_text(content)
          with self.assertRaisesRegex(ValueError, f'bench.json: {message}'):
            read_benchmarks(path)
    with self.assertRaisesRegex(ValueError, 'unknown benchmark format'):
      parse_benchmarks('{}', format='nope')
    with self.assertRaisesRegex(ValueError, 'not a jmh file|not a JMH file'):
      parse_benchmarks('{}', format='jmh')
    with self.assertRaisesRegex(ValueError, r'benchmarks\[0\]'):
      parse_benchmarks('{"qaboard_benchmarks": 1, "benchmarks": [{"name": "a"}]}')
    # forced
    self.assertEqual(parse_benchmarks((fixtures / 'hyperfine.json').read_text(), format='hyperfine').source, 'hyperfine')

  def test_write_benchmarks(self):
    with tempfile.TemporaryDirectory() as tmp:
      path = write_benchmarks(Path(tmp) / 'tiles.benchmarks.json', [
        {'name': 'render/tile_256', 'group': 'render', 'value': 4.2, 'unit': 'ms', 'stats': {'median': 4.2, 'iqr': 0.1}},
        Benchmark(name='startup', value=0.4),
      ], context={'machine': 'ci-runner-07', 'cpu_count': 8}, source='kitefin-bench')
      data = json.loads(path.read_text())
      self.assertEqual(data['source'], 'kitefin-bench')
      self.assertEqual(data['context'], {'machine': 'ci-runner-07', 'cpu_count': 8})
      self.assertEqual(data['benchmarks'][0]['unit'], 's')
      self.assertAlmostEqual(data['benchmarks'][0]['stats']['iqr'], 1e-4)
      self.assertEqual(data['benchmarks'][1], {'name': 'startup', 'value': 0.4, 'unit': 's'})

  def test_metrics(self):
    metrics = benchmark_metrics(fixtures / 'pytest-benchmark.json')
    self.assertEqual(list(metrics), ['tests_test_codec_py_test_encode_64', 'tests_test_codec_py_test_encode_4096', 'tests_test_frames_py_test_parse_frame'])
    encode = metrics['tests_test_codec_py_test_encode_64']
    self.assertAlmostEqual(encode, 1.9787212836584707e-06)
    # in seconds, shown in the suite's typical unit
    self.assertEqual(encode.definition, {
      'label': 'tests/test_codec.py::test_encode[64]', 'short_label': 'test_encode[64]', 'suffix': ' µs', 'scale': 1e6,
      'smaller_is_better': True, 'group': 'Benchmarks/codec',
    })
    self.assertEqual(benchmark_metrics(fixtures / 'pytest-benchmark.json', unit='ms')['tests_test_frames_py_test_parse_frame'].definition['suffix'], ' ms')
    with self.assertRaises(ValueError):
      benchmark_metrics(fixtures / 'pytest-benchmark.json', unit='hours')

  def test_metrics_of_load_tests_name_their_scenario(self):
    shorts = [metric.definition['short_label'] for metric in benchmark_metrics(fixtures / 'k6-summary-export.json').values()]
    self.assertEqual(len(set(shorts)), len(shorts))
    self.assertIn('browse/p50', shorts)
    # one scenario: the short name is enough
    self.assertIn('p50', [metric.definition['short_label'] for metric in benchmark_metrics(fixtures / 'vegeta.json').values()])

  def test_metrics_options(self):
    benchmarks = read_benchmarks(fixtures / 'google-benchmark-repetitions.json')
    medians = benchmark_metrics(benchmarks, statistic='median', prefix='planner_')
    self.assertEqual(list(medians), ['planner_bm_planroute_grid_256', 'planner_bm_planroute_grid_1024'])
    self.assertAlmostEqual(medians['planner_bm_planroute_grid_256'], 169.142120934517e-6)
    # benchmarks without the statistic are left out
    self.assertEqual(list(benchmark_metrics(read_benchmarks(fixtures / 'google-benchmark.json'), statistic='median')), [])
    jmh = benchmark_metrics(fixtures / 'jmh.json')
    lookup = jmh['com_kitefin_telemetry_routebenchmark_lookup']
    self.assertEqual((lookup.definition['suffix'], lookup.definition['smaller_is_better']), (' ops/s', False))
    self.assertNotIn('scale', lookup.definition)

  def test_metric_groups(self):
    self.assertEqual(metric_group(Benchmark(name='encode/64', value=1, group='encode')), 'Benchmarks/encode')
    self.assertEqual(metric_group(Benchmark(name='startup', value=1)), 'Benchmarks')
    # the benchmark's group can have levels, empty ones are skipped
    self.assertEqual(metric_group(Benchmark(name='t', value=1, group='/tests//test_codec.py'), 'Benchmarks/codec'), 'Benchmarks/codec/tests/test_codec.py')
    # too long: the top-level group
    self.assertEqual(metric_group(Benchmark(name='t', value=1, group='x' * 300)), 'Benchmarks')
    google = benchmark_metrics(fixtures / 'google-benchmark.json', group='Perf')
    self.assertTrue(google)
    self.assertEqual({metric.definition['label']: metric.definition['group'] for metric in google.values()}['BM_Checksum'], 'Perf')
    for metric in google.values():
      self.assertEqual(metric.definition['group'].split('/')[0], 'Perf')
      self.assertNotIn('aggregation', metric.definition)
      self.assertEqual(clean_definition(metric.definition)[1], [])

  def test_metric_keys(self):
    keys = metric_keys(['encode/64', 'encode.64', 'constructor', 'x' * 300, '[]', 'Decode'])
    self.assertRegex(keys['encode/64'], r'^encode_64_[0-9a-f]{8}$')
    self.assertNotEqual(keys['encode/64'], keys['encode.64'])
    self.assertRegex(keys['constructor'], r'^constructor_[0-9a-f]{8}$')
    self.assertLessEqual(len(keys['x' * 300]), 200)
    self.assertRegex(keys['[]'], r'^_[0-9a-f]{8}$')
    self.assertEqual(keys['Decode'], 'decode')
    # stable
    self.assertEqual(metric_keys(['encode/64', 'encode.64']), metric_keys(['encode.64', 'encode/64']))


def imported_modules(path: Path):
  """The modules a file imports, relative imports as '.name'"""
  import ast
  names = set()
  for node in ast.walk(ast.parse(path.read_text())):
    if isinstance(node, ast.Import):
      names.update(alias.name for alias in node.names)
    elif isinstance(node, ast.ImportFrom):
      names.add('.' * node.level + (node.module or ''))
  return names


def loaded_by_the_cli():
  """The qaboard modules `import qaboard` and the `qa` CLI's module load, in a fresh interpreter"""
  import subprocess
  import sys
  import tempfile
  code = "import sys, qaboard, qaboard.qa; print(' '.join(m for m in sys.modules if m.startswith('qaboard')))"
  with tempfile.TemporaryDirectory() as tmp:
    process = subprocess.run([sys.executable, '-c', code], cwd=tmp, capture_output=True, text=True, check=True,
                             env={**os.environ, 'QA_NO_CHECK_FOR_UPDATES': '1'})
  return set(process.stdout.split())


class TestIsolation(unittest.TestCase):
  """Projects import qaboard.benchmarks from their run(): it doesn't weigh on `import qaboard` or the `qa` CLI, and needs
  only the standard library and qaboard.metrics."""
  def test_imports_only_the_standard_library(self):
    import sys
    path = Path(__file__).resolve().parent.parent / 'qaboard' / 'benchmarks.py'
    allowed = set(sys.stdlib_module_names) | {'.metrics'}
    for name in imported_modules(path):
      self.assertTrue((name if name.startswith('.') else name.split('.')[0]) in allowed, f'benchmarks.py imports {name}')

  def test_not_loaded_by_import_qaboard_or_the_cli(self):
    self.assertNotIn('qaboard.benchmarks', loaded_by_the_cli())


if __name__ == '__main__':
  unittest.main()
