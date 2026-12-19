"""
Test reports of other formats than JUnit XML, read into the same tests as qaboard/junit.py's, so that the metrics,
`merge_reports`, the comparison with the reference and Trends work the same for all of them:

    go test -json ./... > go-test.json              # Go's test2json events (also gotestsum --jsonfile)
    dotnet test --logger "trx;LogFileName=tests.trx"   # .NET's TRX (VSTest, MSTest, xUnit.net, NUnit)
    npx playwright test --reporter=json ...           # any CTRF reporter: ctrf-report.json (Jest, Playwright, Cypress, Vitest...)
    node --test --test-reporter=tap > tests.tap       # TAP (node:test, tape, Perl, bats...)

    from qaboard.test_reports import read_test_report

A test is {id, classname, name, status, time}, like `parse_junit`'s: `id` is "classname::name" (the package, the class,
the suites), matched with the reference's; `status` one of passed, failed, error, skipped, flaky; `time` in seconds.
The web app reads the same formats into the same tests (webapp/src/viewers/junit/formats.js): both are tested on
tests/fixtures/test-reports/, whose *.expected.json files are the expected result. Change one, change the other.
Files are recognized by their names (`is_test_report`, like is_test_report in webapp/src/viewers/fileTypes.js), their
format by their content (`detect_format`).

Like qaboard/junit.py: only the standard library.
Docs: /docs/viewers#test-reports
"""
import json
import re
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from typing import Any

from .junit import is_junit, merged_status, parse_junit

FORMATS = ('junit', 'go', 'trx', 'ctrf', 'tap')

# Like the web app (webapp/src/viewers/fileTypes.js, both tested on tests/fixtures/file-types.json)
GO_PATTERN = re.compile(r'(^|/)([^/]*[._-])?go-?test\.(json|jsonl|ndjson)$', re.IGNORECASE)
CTRF_PATTERN = re.compile(r'(^|/)([^/]*[._-])?ctrf([._-]report)?\.json$', re.IGNORECASE)
OTHER_PATTERN = re.compile(r'\.(trx|tap)$', re.IGNORECASE)


def is_test_report(path: str | Path) -> bool:
  """
  Whether a file is named like a test report the web app's test viewer shows: JUnit XML (junit.xml, *.junit.xml,
  TEST-*.xml), go test -json (go-test.json, *.gotest.json), TRX (*.trx), CTRF (ctrf-report.json, *.ctrf.json), TAP (*.tap)
  """
  posix = Path(path).as_posix()
  return is_junit(posix) or bool(GO_PATTERN.search(posix) or CTRF_PATTERN.search(posix) or OTHER_PATTERN.search(posix))


def _test(classname: str, name: str, status: str, time: float) -> dict[str, Any]:
  return {'id': f"{classname}::{name}" if classname else name, 'classname': classname, 'name': name, 'status': status, 'time': time}


def _numbered(tests: list[dict[str, Any]]) -> list[dict[str, Any]]:
  """Tests listed twice get a suffix, " #2", like parse_junit's"""
  seen: Counter = Counter()
  for test in tests:
    seen[test['id']] += 1
    if seen[test['id']] > 1:
      test['id'] = f"{test['id']} #{seen[test['id']]}"
  return tests


def _float(value: Any) -> float:
  return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


# ---------------------------------------------------------------------------- go test -json

# `go test -bench` reports benchmarks like tests: they are benchmark files (qaboard/benchmarks.py), not tests
GO_BENCHMARK = re.compile(r'^Benchmark($|[^a-z])')


def parse_go(text: str) -> list[dict[str, Any]]:
  """
  `go test -json`'s events (test2json), one JSON object per line: a test per Package and Test, subtests included
  ("TestVarint/large"). A test that runs several times in the stream (gotestsum --rerun-fails) is one test, flaky when
  it failed then passed. A package that failed without a failed test (it didn't build, it panicked) is a test that
  errored, named "(build failed)" or "(package failed)"; tests it left running failed.
  """
  order: list[tuple[str, str]] = []
  statuses: dict[tuple[str, str], list[str]] = {}
  times: dict[tuple[str, str], float] = {}
  running: dict[str, dict[str, None]] = {}  # by package, the tests started and not ended, in order
  failed: set[str] = set()  # the packages with a failed test in their last run

  def add(key: tuple[str, str], status: str, time: float = 0.0) -> None:
    if key not in statuses:
      order.append(key)
      statuses[key] = []
      times[key] = time
    statuses[key].append(status)

  for line in text.splitlines():
    line = line.strip()
    if not line.startswith('{'):
      continue
    try:
      event = json.loads(line)
    except ValueError:
      continue
    if not isinstance(event, dict):
      continue
    action, package, test = event.get('Action'), event.get('Package'), event.get('Test')
    if not package or not isinstance(package, str) or not isinstance(action, str):
      continue  # build-output, build-fail: their package's "fail" says it
    if not test:
      if action == 'start':
        running[package] = {}
        failed.discard(package)
      elif action in ('pass', 'fail'):
        for left in running.pop(package, {}):
          add((package, left), 'failed')
          failed.add(package)
        name = '(build failed)' if event.get('FailedBuild') else '(package failed)'
        if action == 'fail' and package not in failed:
          add((package, name), 'error')
        elif action == 'pass':
          for name in ('(build failed)', '(package failed)'):
            if (package, name) in statuses:
              add((package, name), 'passed')
      continue
    if not isinstance(test, str) or GO_BENCHMARK.match(test):
      continue
    if action == 'run':
      running.setdefault(package, {})[test] = None
    elif action in ('pass', 'fail', 'skip'):
      running.get(package, {}).pop(test, None)
      if action == 'fail':
        failed.add(package)
      add((package, test), {'pass': 'passed', 'fail': 'failed', 'skip': 'skipped'}[action], _float(event.get('Elapsed')))
  return [_test(package, test, merged_status(statuses[(package, test)]), times[(package, test)]) for package, test in order]


# ---------------------------------------------------------------------------- TRX

TRX_STATUSES = {
  'passed': 'passed', 'passedbutrunaborted': 'passed', 'warning': 'passed', 'completed': 'passed',
  'failed': 'failed', 'timeout': 'failed', 'aborted': 'failed',
  'error': 'error', 'disconnected': 'error',
  'notexecuted': 'skipped', 'notrunnable': 'skipped', 'inconclusive': 'skipped', 'pending': 'skipped', 'inprogress': 'skipped',
}


def _trx_duration(value: str | None) -> float:
  """"00:00:01.2345670" in seconds"""
  match = re.match(r'^(?:(\d+)\.)?(\d+):(\d+):(\d+(?:\.\d+)?)$', (value or '').strip())
  if not match:
    return 0.0
  days, hours, minutes, seconds = match.groups()
  return int(days or 0) * 86400 + int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def _local(tag: str) -> str:
  return tag.rsplit('}', 1)[-1]


def parse_trx(content: bytes | str) -> list[dict[str, Any]]:
  """
  A TRX file (dotnet test --logger trx, vstest.console /logger:trx): a test per <UnitTestResult>, its class from its
  <UnitTest>'s <TestMethod className>, its name without the class (xUnit.net names tests "Namespace.Class.Method").
  Passed, failed (also Timeout, Aborted), error, skipped (NotExecuted, Inconclusive...).
  """
  root = ET.fromstring(content)
  if _local(root.tag) != 'TestRun':
    raise ValueError(f"not a TRX file: its root is <{_local(root.tag)}>, not <TestRun>")
  classes: dict[str, str] = {}
  for element in root.iter():
    if _local(element.tag) == 'UnitTest':
      method = next((child for child in element if _local(child.tag) == 'TestMethod'), None)
      if method is not None:
        classes[element.get('id') or ''] = method.get('className') or ''
  tests = []
  for element in root.iter():
    if _local(element.tag) != 'UnitTestResult':
      continue
    classname = classes.get(element.get('testId') or '', '')
    # "Kitefin.Tests.Codec, Kitefin.Tests, Version=1.0.0.0": the assembly-qualified name of older MSTest
    classname = classname.split(',')[0].strip()
    name = element.get('testName') or ''
    if classname and name.startswith(f"{classname}."):
      name = name[len(classname) + 1:]
    status = TRX_STATUSES.get((element.get('outcome') or '').lower(), 'error')
    tests.append(_test(classname, name, status, _trx_duration(element.get('duration'))))
  return _numbered(tests)


# ---------------------------------------------------------------------------- CTRF

def _ctrf_suites(test: dict[str, Any]) -> list[str]:
  """CTRF 0.3's suites are a list; older reporters wrote "file > describe" in a string"""
  suite = test.get('suite')
  if isinstance(suite, list):
    return [str(s) for s in suite if s not in (None, '')]
  if isinstance(suite, str) and suite:
    return [part.strip() for part in suite.split(' > ') if part.strip()]
  return []


def ctrf_classname(test: dict[str, Any]) -> str:
  suites = _ctrf_suites(test)
  if suites:
    return ' > '.join(suites)
  file_path = test.get('filePath')
  return file_path if isinstance(file_path, str) else ''


def ctrf_status(test: dict[str, Any]) -> str:
  """
  passed, flaky (`flaky`, or a failed attempt before the final pass), failed, skipped (also pending and other: CTRF
  says neither passed nor failed)
  """
  status = test.get('status')
  if status == 'passed':
    attempts = test.get('retryAttempts')
    attempts = attempts if isinstance(attempts, list) else []
    failed_before = any(isinstance(a, dict) and a.get('status') == 'failed' for a in attempts)
    return 'flaky' if test.get('flaky') is True or failed_before else 'passed'
  if status == 'failed':
    return 'failed'
  return 'skipped'


def parse_ctrf(data: Any) -> list[dict[str, Any]]:
  """
  A CTRF report (Common Test Report Format, ctrf.io: {"reportFormat": "CTRF", "results": {"tool", "summary", "tests"}}):
  a test per entry of results.tests, its class its suites ("auth > login"), else its file. Durations are in ms.
  """
  results = data.get('results') if isinstance(data, dict) else None
  if not isinstance(results, dict) or not isinstance(results.get('tests'), list):
    raise ValueError('not a CTRF report: no results.tests')
  tests = []
  for test in results['tests']:
    if not isinstance(test, dict):
      continue
    tests.append(_test(ctrf_classname(test), str(test.get('name') or ''), ctrf_status(test), _float(test.get('duration')) / 1000))
  return _numbered(tests)


# ---------------------------------------------------------------------------- TAP

TAP_POINT = re.compile(r'^(not ok|ok)\b\s*(\d+)?\s*(?:-\s*)?(.*)$')
TAP_DIRECTIVE = re.compile(r'(?<!\\)#\s*(skip\S*|todo)\b\s*(.*)$', re.IGNORECASE)


def _tap_value(value: str) -> str:
  value = value.strip()
  if len(value) >= 2 and value[0] == value[-1] == "'":
    return value[1:-1].replace("''", "'")
  if len(value) >= 2 and value[0] == value[-1] == '"':
    return value[1:-1]
  return value


def _tap_duration(lines: list[str]) -> float:
  """The time of a test point's YAML block, node:test's duration_ms"""
  for line in lines:
    match = re.match(r'^\s*duration_ms:\s*(\S+)\s*$', line)
    if match:
      try:
        return float(_tap_value(match.group(1))) / 1000
      except ValueError:
        return 0.0
  return 0.0


def parse_tap(text: str) -> list[dict[str, Any]]:
  """
  TAP (Test Anything Protocol, versions 12 to 14): a test per test point, "ok", "not ok", with SKIP (skipped) and TODO
  (skipped when not ok: an expected failure) directives. Subtests (indented by 4 spaces) are grouped under the test
  point that ends them, which isn't a test itself unless it failed when none of its subtests did. node:test's
  duration_ms is the time. "Bail out!" is a test that errored.
  """
  lines = text.splitlines()
  pending: dict[int, list[dict[str, Any]]] = {}
  in_yaml: int | None = None
  last: dict[str, Any] | None = None
  for line in lines:
    stripped = line.lstrip(' ')
    indent = len(line) - len(stripped)
    if in_yaml is not None:
      if stripped.startswith('...') and indent <= in_yaml:
        in_yaml = None
      elif last is not None:
        last['yaml'].append(line)
      continue
    if stripped.startswith('---') and last is not None and indent >= last['indent']:
      in_yaml = indent
      continue
    level = indent // 4
    if stripped.startswith('Bail out!'):
      pending.setdefault(level, []).append({'path': ['Bail out!'], 'status': 'error', 'yaml': [], 'indent': indent})
      last = None
      continue
    match = TAP_POINT.match(stripped)
    if not match:
      continue
    ok, number, description = match.groups()
    status = 'passed' if ok == 'ok' else 'failed'
    directive = TAP_DIRECTIVE.search(description)
    if directive:
      description = description[:directive.start()]
      if directive.group(1).lower().startswith('skip'):
        status = 'skipped'
      elif status == 'failed':
        status = 'skipped'
    name = description.strip().replace('\\#', '#') or f"#{number or len(pending.get(level, [])) + 1}"
    children = pending.pop(level + 1, [])
    for deeper in [lvl for lvl in pending if lvl > level + 1]:
      children.extend(pending.pop(deeper))
    point: dict[str, Any] = {'path': [name], 'status': status, 'yaml': [], 'indent': indent}
    if children:
      for child in children:
        child['path'] = [name, *child['path']]
      pending.setdefault(level, []).extend(children)
      if status == 'failed' and not any(child['status'] in ('failed', 'error') for child in children):
        pending[level].append(point)
    else:
      pending.setdefault(level, []).append(point)
    last = point
  points = [point for level in sorted(pending) for point in pending[level]]
  return _numbered([_test(' > '.join(p['path'][:-1]), p['path'][-1], p['status'], _tap_duration(p['yaml'])) for p in points])


# ---------------------------------------------------------------------------- any of them

def detect_format(content: bytes | str) -> str | None:
  """The format of a test report, from its content: junit, trx, go, ctrf, tap, or None"""
  text = content.decode('utf-8', errors='replace') if isinstance(content, bytes) else content
  start = text.lstrip('\ufeff \t\r\n')[:2048]
  if start.startswith('<'):
    return 'trx' if re.search(r'<TestRun[\s>]', start) else 'junit'
  if start.startswith('{'):
    first = start.split('\n', 1)[0]
    if '"Action"' in first:
      return 'go'
    if '"reportFormat"' in start or '"results"' in start:
      return 'ctrf'
    return None
  if re.search(r'^\s*(TAP version \d+|1\.\.\d+|(not )?ok\b)', start, re.MULTILINE):
    return 'tap'
  return None


def parse_test_report(content: bytes | str, name: str = 'the file') -> list[dict[str, Any]]:
  """
  The tests of a report of any of FORMATS, detected from its content, as parse_junit's. Raises ValueError for content
  that isn't a test report; `name` says which file in the message.
  """
  format = detect_format(content)
  if format is None:
    raise ValueError(f"{name} is not a test report: expected one of JUnit XML, go test -json, TRX, CTRF or TAP")
  if format == 'junit':
    return parse_junit(content, name)
  try:
    if format == 'go':
      return parse_go(content.decode('utf-8', errors='replace') if isinstance(content, bytes) else content)
    if format == 'trx':
      return parse_trx(content)
    if format == 'ctrf':
      return parse_ctrf(json.loads(content))
    return parse_tap(content.decode('utf-8', errors='replace') if isinstance(content, bytes) else content)
  except (ValueError, ET.ParseError) as e:
    raise ValueError(f"{name} is not a test report ({format}): {e}") from None


def read_test_report(path: str | Path) -> list[dict[str, Any]]:
  """The tests of a test report file, see parse_test_report"""
  return parse_test_report(Path(path).read_bytes(), str(path))
